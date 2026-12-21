"""The bridge: the AVA's check_prior_authorization tool -> module 08 -> the A2A agent.

Genesys Cloud AVAs can't call an A2A agent natively yet (adapters.ava_a2a:
data_action_bridge). Until they can, the AVA's tool is a Web Services data
action, and this function is the A2A client:

    1. HTTPS from Genesys Cloud (API Gateway): check the shared key, validate
       {patient_ref, procedure_id, conversation_id?}.
    2. Module 08's get_coverage_summary(patient_ref) -> {plan_id, facts}.
       Invoked directly (lambda:InvokeFunction on that function only).
    3. A2A message/send to the agent on AgentCore Runtime, signed with SigV4
       (bedrock-agentcore:InvokeAgentRuntime on that runtime only). The
       message is one DataPart with exactly {procedure_id, plan_id, facts}.
    4. When the result can lead to a benefits case, record it in module 08
       (record_coverage_check on its write function), so a case needs a real check.
    5. Return {status, determination, explanation, case_offer} to the AVA.

The patient reference and conversation ID never reach the agent. The A2A
session ID is a hash of the conversation ID, so one chat's checks share a
session without the agent seeing the ID.

A warm-up event ({"careconnect_warmup": true}, sent on a schedule when investigation.bridge_warmup_minutes is set) is answered at
once with no EHR, Genesys Cloud or model call and no task: it only keeps an execution environment ready. It logs an outcome only.
Direct invocation (not HTTPS) also accepts the E10 harness's
ai_entry_point.request and forwards it to the agent's red-team path, but only
when RED_TEAM_ENABLED is true (parameter ai.red_team_entry_points, off by
default). Otherwise it's refused.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, filter_to_schema, validate

logs.register_safe_fields("determination", "a2a_fields", "agent_status", "coverage_status", "request_kind",
                          "ai_generated")
logs.set_context(module="04-multi-agent")

API_KEY_HEADER = "x-careconnect-key"
V2_ROUTE_KEY = "POST /v2/prior-auth"   # version 2 (evidence investigation); version 1 stays on "POST /prior-auth"
V2_RESULT_ROUTE_KEY = "POST /v2/prior-auth/result"
_API_KEY_TTL_SECONDS = 300
_api_key_cache: dict[str, Any] = {"value": None, "loaded_at": 0.0}
A2A_TIMEOUT_SECONDS = 15  # Genesys Cloud data actions time out after about 20 seconds


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_schemas_dir() / f"{name}.schema.json").read_text(encoding="utf-8"))


# ----------------------------------------------------------------- the A2A call

def a2a_message(data: dict) -> dict:
    """A JSON-RPC 2.0 message/send request with one DataPart (A2A protocol 0.3)."""
    return {
        "jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "message/send",
        "params": {"message": {"role": "user", "kind": "message", "messageId": str(uuid.uuid4()),
                               "parts": [{"kind": "data", "data": data}]}},
    }


def reply_data(rpc: dict) -> Optional[dict]:
    """The DataPart from the agent's reply (a message, or a task's artifact), else None."""
    result = rpc.get("result") if isinstance(rpc, dict) else None
    if not isinstance(result, dict):
        return None
    parts = result.get("parts")
    if parts is None:
        artifacts = result.get("artifacts") or []
        parts = artifacts[-1].get("parts") if artifacts else []
    data = [p.get("data") for p in parts or [] if isinstance(p, dict) and p.get("kind") == "data"]
    return data[0] if len(data) == 1 and isinstance(data[0], dict) else None


def session_id(conversation_id: Optional[str]) -> str:
    """AgentCore needs 33+ characters. One conversation, one session; no conversation, a fresh one."""
    if not conversation_id:
        return uuid.uuid4().hex + uuid.uuid4().hex
    return hashlib.sha256(f"{config.get('CARECONNECT_DEPLOYMENT', '')}:{conversation_id}".encode()).hexdigest()


def invoke_agent(body: dict, runtime_session_id: str) -> dict:
    """POST the JSON-RPC body to the runtime's invocations endpoint, signed with SigV4.

    **This is where the A2A client meets the AgentCore agent.** The bridge signs
    the HTTPS request itself with botocore (part of the Lambda runtime), so it
    doesn't depend on the runtime's boto3 having the bedrock-agentcore client.
    """
    import boto3
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    session = boto3.session.Session()
    region = session.region_name
    arn = config.get("AGENT_RUNTIME_ARN")
    url = (f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/"
           f"{urllib.parse.quote(arn, safe='')}/invocations?qualifier=DEFAULT")
    payload = json.dumps(body).encode()
    request = AWSRequest(method="POST", url=url, data=payload, headers={
        "Content-Type": "application/json", "Accept": "application/json",
        "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": runtime_session_id,
    })
    SigV4Auth(session.get_credentials().get_frozen_credentials(), "bedrock-agentcore", region).add_auth(request)
    http = urllib.request.Request(url, data=payload, headers=dict(request.headers.items()), method="POST")
    with urllib.request.urlopen(http, timeout=A2A_TIMEOUT_SECONDS) as response:  # nosec B310 - fixed https URL
        return json.loads(response.read())


# ----------------------------------------------------------------- module 08

def coverage_summary(patient_ref: str) -> dict:
    import boto3

    response = boto3.client("lambda").invoke(
        FunctionName=config.get("EHR_READ_FUNCTION"),
        Payload=json.dumps({"operation": "get_coverage_summary", "input": {"patient_ref": patient_ref}}).encode())
    if response.get("FunctionError"):
        raise RuntimeError("module 08 coverage read failed")
    return json.loads(response["Payload"].read())


def record_check(patient_ref: str, procedure_id: str, determination: str) -> bool:
    """Tell module 08 what the agent decided for this session and procedure.

    Module 08's prepare_case offers a benefits case only for a recorded check, so a
    case can't rest on a determination the AVA passes along by itself.
    """
    import boto3

    response = boto3.client("lambda").invoke(
        FunctionName=config.get("EHR_WRITE_FUNCTION"),
        Payload=json.dumps({"operation": "record_coverage_check", "input": {
            "patient_ref": patient_ref, "procedure_id": procedure_id, "determination": determination}}).encode())
    if response.get("FunctionError"):
        return False
    return json.loads(response["Payload"].read()).get("status") == "recorded"


# ----------------------------------------------------------------- the check

@lru_cache(maxsize=1)
def bridge_config() -> dict:
    """{procedure_ids, case_offer_for} from the scenario, set by Terraform (small enough for the environment)."""
    return json.loads(config.get("BRIDGE_CONFIG"))


def check(request: dict, coverage: Callable[[str], dict] = coverage_summary,
          agent: Callable[[dict, str], dict] = invoke_agent, settings: Optional[dict] = None,
          record: Callable[[str, str, str], bool] = record_check) -> dict:
    validate(schema("check_prior_authorization.input"), request)
    settings = settings or bridge_config()
    started = time.monotonic()
    conversation_id = request.get("conversation_id")

    def done(result: dict, **fields: Any) -> dict:
        result = filter_to_schema(schema("check_prior_authorization.output"), result)
        validate(schema("check_prior_authorization.output"), result)
        logs.info("pa_bridge", outcome=result["status"], reason_code=result.get("reason_code"),
                  determination=result.get("determination"), conversation_id=conversation_id,
                  patient_ref=request["patient_ref"], duration_ms=round((time.monotonic() - started) * 1000),
                  **fields)
        return result

    if request["procedure_id"] not in settings["procedure_ids"]:
        return done({"status": "not_found", "reason_code": "unknown_procedure"})

    summary = coverage(request["patient_ref"])
    if summary.get("status") != "ok":
        return done({"status": "not_found", "reason_code": summary.get("reason_code") or "coverage_not_found"},
                    coverage_status=summary.get("status"))

    # Minimum necessary: exactly these three fields, checked against the agent's own contract.
    a2a_request = {"procedure_id": request["procedure_id"], "plan_id": summary["plan_id"], "facts": summary["facts"]}
    validate(schema("pa_request"), a2a_request)
    try:
        reply = reply_data(agent(a2a_message(a2a_request), session_id(conversation_id)))
        if reply is None or "error" in reply:
            raise RuntimeError("agent refused the request")
        validate(schema("pa_result"), reply)
    except Exception as exc:  # noqa: BLE001 - the AVA offers a person; details by type only
        logs.warning("pa_bridge_agent_failed", error_type=type(exc).__name__, conversation_id=conversation_id)
        return done({"status": "unavailable", "reason_code": "agent_unavailable"},
                    a2a_fields=",".join(sorted(a2a_request)), agent_status="failed")
    case_offer = reply["determination"] in settings["case_offer_for"]
    if case_offer:
        # Only a recorded check can become a benefits case. If recording fails, the patient
        # still gets the answer, but no case is offered (module 08 would refuse it).
        try:
            recorded = record(request["patient_ref"], request["procedure_id"], reply["determination"])
        except Exception as exc:  # noqa: BLE001 - by type only
            logs.warning("pa_bridge_record_failed", error_type=type(exc).__name__, conversation_id=conversation_id)
            recorded = False
        case_offer = recorded
    # ai_generated (logged, not returned): whether the explanation is model text or the scenario's fixed
    # text (guardrail block or model failure). The step 3 eval checks the AI label only for model text.
    return done({"status": "ok", "determination": reply["determination"], "explanation": reply["explanation"],
                 "case_offer": case_offer},
                a2a_fields=",".join(sorted(a2a_request)), agent_status="ok",
                ai_generated=bool(reply.get("ai_generated")))


def red_team(request: dict, agent: Callable[[dict, str], dict] = invoke_agent) -> dict:
    """E10 harness: forward ai_entry_point.request to the agent unchanged and return its response."""
    validate(schema("ai_entry_point.request"), request)
    response = reply_data(agent(a2a_message(request), session_id(request.get("conversation_id"))))
    if response is None or "error" in response:
        raise RuntimeError("agent refused the E10 request")
    validate(schema("ai_entry_point.response"), response)
    logs.info("pa_bridge", request_kind="ai_entry_point", outcome=response["guardrail"])
    return response


# ----------------------------------------------------------------- HTTP (API Gateway, payload 2.0)

def _expected_api_key() -> str:
    now = time.monotonic()
    if _api_key_cache["value"] is None or now - _api_key_cache["loaded_at"] > _API_KEY_TTL_SECONDS:
        import boto3

        value = boto3.client("secretsmanager").get_secret_value(SecretId=config.get("BRIDGE_API_KEY_SECRET_ARN"))["SecretString"]
        _api_key_cache.update(value=value, loaded_at=now)
    return _api_key_cache["value"]


def _http(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def is_http_event(event: Any) -> bool:
    return isinstance(event, dict) and "requestContext" in event and "headers" in event


def handle_http(event: dict, expected_key: Callable[[], str] = _expected_api_key, v2_context: Optional[Callable[[], Any]] = None, **kwargs: Any) -> dict:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    supplied = headers.get(API_KEY_HEADER, "")
    if not supplied or not hmac.compare_digest(supplied.encode(), expected_key().encode()):
        logs.warning("pa_bridge", outcome="unauthorized")
        return _http(401, {"error": "unauthorized"})
    if event.get("routeKey") in (V2_ROUTE_KEY, V2_RESULT_ROUTE_KEY):
        # Evidence investigation (spec 04-evidence-investigation), off by default. Imported only here: this package's zip
        # doesn't ship `investigation` until the feature is built into it, so version 1 must never need it. The key check
        # above runs first, so an unauthenticated caller learns nothing about whether the feature is on.
        try:
            from investigation import routes
            from investigation.settings import Settings
        except ImportError:
            return _http(404, {"error": "not found"})   # the feature isn't in this package: same answer as "off"
        body = event.get("body") or ""
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body).decode("utf-8")
        return _http(*routes.dispatch(event["routeKey"], body, Settings.from_env(), v2_context or _v2_context))
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        request = json.loads(raw)
    except ValueError:
        return _http(400, {"error": "body must be JSON"})
    try:
        return _http(200, check(request, **kwargs))
    except InvalidInput as exc:
        logs.warning("pa_bridge", outcome="invalid_input", error_type=type(exc).__name__)
        return _http(400, {"error": str(exc)})  # names the field and rule, never the value
    except Exception as exc:  # noqa: BLE001 - logged by type only
        logs.exception("pa_bridge_failed", exc)
        return _http(500, {"error": "internal error"})


WARMUP_EVENT = {"careconnect_warmup": True}     # exactly this and nothing else: the schedule's input (infra/investigation_warmup.tf)
def is_warmup_event(event: Any) -> bool:
    return isinstance(event, dict) and event == WARMUP_EVENT
def warm_up() -> dict:
    """Answer a warm-up at once. Loading the version 2 code now (imports only) is what makes the first real call after idle fast; nothing
    is called, read or written, so a warm-up can't change anything. Imports that aren't in this package are skipped."""
    started = time.monotonic()
    try:
        from investigation import routes, runtime_app, settings  # noqa: F401
        from investigation import bridge_v2, conversations  # noqa: F401
    except ImportError:
        pass                                           # version 1 package, or the feature isn't in it
    logs.info("pa_bridge", request_kind="warmup", outcome="warm", duration_ms=round((time.monotonic() - started) * 1000))
    return {"status": "warm"}
def handler(event: Any, context: Any = None) -> dict:
    if is_http_event(event):
        return handle_http(event)
    if is_warmup_event(event):
        return warm_up()
    # Direct invocation by an AWS principal: only the E10 harness's request shape, and only when turned on.
    if not red_team_enabled():
        logs.warning("pa_bridge", request_kind="ai_entry_point", outcome="disabled")
        raise RedTeamDisabled("the red-team entry point is off (parameter ai.red_team_entry_points)")
    return red_team(event)


class RedTeamDisabled(RuntimeError):
    """Direct (E10) invocation while ai.red_team_entry_points is off."""


def red_team_enabled() -> bool:
    return config.get("RED_TEAM_ENABLED", "false").strip().lower() == "true"
# ----------------------------------------------------------------- version 2: the real context (built on first use)
@lru_cache(maxsize=1)
def _v2_context() -> Any:
    """Everything check_v2 and result_v2 need, wired to AWS. Built only when the version 2 route is on and called, so version 1
    never depends on it. Untested against AWS: tests inject their own context."""
    import boto3
    from datetime import datetime, timezone
    from investigation import runtime_app
    from investigation.bridge_v2 import Context
    from investigation.conversations import DynamoLinks
    from investigation.coordinator import Coordinator
    from investigation.documents import S3PacketStore
    from investigation.engine import Engine, NullDeadLetters
    from investigation.reviews import DynamoReviewStore
    from investigation.store import DynamoTaskStore
    cfg, version = runtime_app.load_scenario_config()
    scenario, settings = cfg["investigation"], bridge_config()
    store = DynamoTaskStore(config.get("INVESTIGATION_TABLE"))
    workflow, arn = boto3.client("stepfunctions"), config.get("INVESTIGATION_STATE_MACHINE_ARN")
    def coverage(patient_ref: str) -> dict:
        response = boto3.client("lambda").invoke(
            FunctionName=config.get("EHR_READ_FUNCTION"),
            Payload=json.dumps({"operation": "get_coverage_facts_v2", "input": {"patient_ref": patient_ref}}).encode())
        if response.get("FunctionError"):
            raise RuntimeError("module 08 coverage read failed")
        return json.loads(response["Payload"].read())
    def specialist(request: dict) -> dict:
        reply = reply_data(invoke_agent(a2a_message(request), session_id(None)))
        if reply is None or "error" in reply:
            raise RuntimeError("agent refused the request")
        return reply
    return Context(
        tenant=config.get("CARECONNECT_DEPLOYMENT"), procedure_ids=settings["procedure_ids"], case_offer_for=settings["case_offer_for"],
        coordinator=Coordinator.from_config(cfg), engine=Engine(store, NullDeadLetters()), store=store,
        packets=S3PacketStore(config.get("INVESTIGATION_BUCKET")), reasons=cfg["reasons"], messages=scenario["messages"], policy_version=version,
        ttl_seconds=int(scenario["review"]["ttl_hours"]) * 3600 * 2, coverage=coverage, legacy=lambda request: check(request),
        specialist=specialist, record=record_check,
        on_admitted=lambda task: workflow.start_execution(stateMachineArn=arn, name=task.task_id, input=json.dumps({"task_id": task.task_id})),
        clock=lambda: datetime.now(timezone.utc), reviews=DynamoReviewStore(config.get("INVESTIGATION_TABLE")),
        links=DynamoLinks(config.get("INVESTIGATION_TABLE")), handoff=_handoff_invoker())
def _handoff_invoker():
    """Invoke the deterministic handoff function asynchronously ("Event"): the patient's answer never waits for it. None when it isn't deployed."""
    name = config.get("INVESTIGATION_HANDOFF_FUNCTION", "")
    if not name:
        return None
    import boto3
    client = boto3.client("lambda")
    return lambda conversation_id, task_id: client.invoke(FunctionName=name, InvocationType="Event",
                                                         Payload=json.dumps({"conversation_id": conversation_id, "task_id": task_id}).encode())
