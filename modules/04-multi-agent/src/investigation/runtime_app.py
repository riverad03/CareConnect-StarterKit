"""What runs inside the investigator's AgentCore Runtime: one investigation per task, started by a task ID.
The runtime hosts the loop and nothing more. Bedrock does the inference (through the governed helper), and the
state machine, not this code, moves the task. This function only reads a task, runs the bounded loop, and keeps the
packet and the tool trace in protected storage.
- The request is a task ID and nothing else. The subject, procedure, criterion, source types and the rules version
  all come from the stored task and the pinned scenario config, so a request can't point the investigation at a
  different patient or widen its scope.
- Wrong state, an unknown task, a criterion the scenario doesn't list, or a rules version that has changed since the
  task was admitted: it refuses and runs nothing.
- A repeat delivery reuses the stored packet instead of paying for a second investigation.
- The response holds a status, IDs, a stop reason and counts. Never a packet, a quotation or document text.
`deps_from_env()` builds the real stores and the governed model from the environment Terraform sets; `investigate()`
takes them as arguments so the same code runs under test with in-memory stores and a scripted model.
"""
from __future__ import annotations
import json
import time
from dataclasses import dataclass
from typing import Any, Callable
from careconnect_lib import config as settings_env, logs
from careconnect_lib.contracts import InvalidInput, validate
from . import observability  # noqa: F401  (registers the investigation log fields)
from .documents import DocumentStore, PacketStore
from .index import PassageIndex
from .loop import Investigator
from .schemas import schema
from .settings import Caps, Settings
from .store import TaskStore
from .tools import LocalToolSet, ScopeContext
@dataclass
class Deps:
    store: TaskStore
    documents: DocumentStore
    index: PassageIndex
    packets: PacketStore
    model: Any                       # a governed model: converse_turn(...)
    criteria: list[dict]             # the scenario's investigation.criteria, from the pinned config
    policy_version: str              # the version of that config
    caps: Caps
    clock: Callable[[], float] = time.monotonic
    # None: the in-process tools. Set: the read tools go through the MCP gateway (investigation.live_connectors_enabled).
    remote_transport: Any = None
def _response(**fields: Any) -> dict:
    response = {k: v for k, v in fields.items() if v is not None}
    validate(schema("investigation_runtime_response"), response)
    return response
def _refuse(reason: str, task_id: Any = None) -> dict:
    logs.warning("investigation_runtime", outcome="rejected", reason_code=reason)
    return _response(status="rejected", reason=reason, task_id=task_id if isinstance(task_id, str) else None)
def investigate(payload: Any, deps: Deps) -> dict:
    """One investigation for one task, or a refusal. Never raises for a bad request."""
    try:
        validate(schema("investigation_runtime_request"), payload)
    except InvalidInput:
        return _refuse("invalid_request")
    task_id = payload["task_id"]
    task = deps.store.get(task_id)
    if task is None:
        return _refuse("unknown_task")
    if task.state != "INVESTIGATING":
        logs.info("investigation_runtime", outcome="noop", task_id=task_id, state=task.state)
        return _response(status="noop", task_id=task_id, reason="wrong_state")
    if task.policy_version != deps.policy_version:
        return _refuse("policy_version_changed", task_id)           # the rules moved on since admission: don't investigate under other rules
    criterion = next((c for c in deps.criteria if c["id"] == task.criterion_id and c["procedure_id"] == task.procedure_id
                      and c["plan_id"] == task.plan_id), None)
    if criterion is None:
        return _refuse("unsupported_criterion", task_id)
    stored = deps.packets.get(task_id)
    if stored is not None:                                          # a repeat delivery: keep what was found
        logs.info("investigation_runtime", outcome="reused", task_id=task_id)
        return _response(status="ok", task_id=task_id, stop_reason=stored["stop_reason"], reused=True)
    scope = ScopeContext(task.tenant, task.subject_key, task.task_id, task.procedure_id, task.criterion_id, task.policy_version,
                         tuple(criterion["source_types"]))
    if deps.remote_transport is not None:
        from .remote_tools import RemoteToolSet
        tools = RemoteToolSet(scope, deps.remote_transport, deps.documents, deps.index)
    else:
        tools = LocalToolSet(scope, deps.documents, deps.index, screen=getattr(deps.model, "screen", None))
    result = Investigator(deps.model, deps.caps, deps.clock).run(tools, criterion["definition"], criterion.get("freshness_days"))
    deps.packets.put(task_id, result.packet)
    deps.packets.put_trace(task_id, tools.trace)
    return _response(status="ok", task_id=task_id, stop_reason=result.stop_reason, tool_calls=result.tool_calls,
                     model_turns=result.model_turns, tokens=result.tokens)
# ----------------------------------------------------------------------------- the real thing
def load_scenario_config() -> tuple[dict, str]:
    """(the whole scenario config, its version) from the object that Terraform wrote and versioned, as the agent does.
    The version is pinned: a process reads exactly the version it was deployed with."""
    bucket = settings_env.get("CARECONNECT_AGENT_CONFIG_BUCKET", "")
    if not bucket:
        raise RuntimeError("no scenario config: set CARECONNECT_AGENT_CONFIG_BUCKET")
    import boto3
    version = settings_env.get("CARECONNECT_AGENT_CONFIG_VERSION", "")
    if not version:
        raise RuntimeError("CARECONNECT_AGENT_CONFIG_VERSION is not set: the rules version must be pinned")
    body = boto3.client("s3").get_object(Bucket=bucket, Key=settings_env.get("CARECONNECT_AGENT_CONFIG_KEY"), VersionId=version)["Body"]
    return json.loads(body.read()), version
def load_investigation_config() -> tuple[list[dict], str]:
    """(criteria, version): the investigation part of the scenario config."""
    cfg, version = load_scenario_config()
    return (cfg.get("investigation") or {}).get("criteria") or [], version
def deps_from_env() -> Deps:
    """The real stores and the governed model, from the environment. Nothing is read from the request."""
    import boto3
    from careconnect_lib.bedrock import GovernedModel
    from .documents import S3DocumentStore, S3PacketStore
    from .index import DynamoPassageIndex
    from .store import DynamoTaskStore
    table = settings_env.get("INVESTIGATION_TABLE")
    bucket = settings_env.get("INVESTIGATION_BUCKET")
    criteria, version = load_investigation_config()
    settings = Settings.from_env()
    transport = None
    if settings.live_connectors_enabled:
        from .remote_tools import sigv4_transport
        transport = sigv4_transport(settings_env.get("INVESTIGATION_GATEWAY_URL"))
    return Deps(store=DynamoTaskStore(table), documents=S3DocumentStore(bucket), index=DynamoPassageIndex(table), packets=S3PacketStore(bucket),
                model=GovernedModel.from_env(), criteria=criteria, policy_version=version, caps=settings.caps, remote_transport=transport)
