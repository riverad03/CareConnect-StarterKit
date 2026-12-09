"""Lambda entry point for the run_triage data action (Genesys Cloud -> AWS).

Module 05's Architect workflow calls the run_triage Web Services data action
when a conversation enters the Nurse Line queue. API Gateway passes the
request here. The function:
    1. checks the shared key in x-careconnect-key (constant-time compare
       against Secrets Manager)
    2. validates {conversation_id}
    3. runs the triage state machine synchronously (Step Functions Express,
       StartSyncExecution) and returns its {status, level}

The state machine writes the result to the conversation itself, so the
workflow only needs to wait. If the state machine fails, the conversation is
still in the Nurse Line queue: the answer is {status: error}.
"""

from __future__ import annotations

import base64
import hmac
import json
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, validate

logs.register_safe_fields("triage_level", "execution_status")
logs.set_context(module="05-orchestration")

API_KEY_HEADER = "x-careconnect-key"
_API_KEY_TTL_SECONDS = 300
_api_key_cache: dict[str, Any] = {"value": None, "loaded_at": 0.0}


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_schemas_dir() / f"{name}.schema.json").read_text(encoding="utf-8"))


def run_triage(request: dict, start_sync: Callable[[str], dict], fail_safe_level: str) -> dict:
    """Validate, run the state machine, and shape its output. start_sync(input_json) -> StartSyncExecution response."""
    validate(schema("run_triage.input"), request)
    started = time.monotonic()
    response = start_sync(json.dumps({"conversation_id": request["conversation_id"]}))
    status = response.get("status", "")
    if status == "SUCCEEDED":
        result = json.loads(response.get("output") or "{}")
    else:
        result = {"status": "error", "level": fail_safe_level}
    validate(schema("run_triage.output"), result)
    logs.info("run_triage", outcome=result["status"], conversation_id=request["conversation_id"],
              triage_level=result["level"], execution_status=status,
              duration_ms=round((time.monotonic() - started) * 1000))
    return result


# ----------------------------------------------------------------- AWS

def _start_sync(input_json: str) -> dict:
    import boto3

    return boto3.client("stepfunctions").start_sync_execution(stateMachineArn=config.get("TRIAGE_STATE_MACHINE_ARN"),
                                                              input=input_json)


def _expected_api_key() -> str:
    now = time.monotonic()
    if _api_key_cache["value"] is None or now - _api_key_cache["loaded_at"] > _API_KEY_TTL_SECONDS:
        import boto3

        value = boto3.client("secretsmanager").get_secret_value(SecretId=config.get("TRIAGE_API_KEY_SECRET_ARN"))["SecretString"]
        _api_key_cache.update(value=value, loaded_at=now)
    return _api_key_cache["value"]


# ----------------------------------------------------------------- HTTP (API Gateway, payload 2.0)

def _http(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def handle_http(event: dict, start_sync: Callable[[str], dict] = _start_sync,
                expected_key: Callable[[], str] = _expected_api_key) -> dict:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    supplied = headers.get(API_KEY_HEADER, "")
    if not supplied or not hmac.compare_digest(supplied.encode(), expected_key().encode()):
        logs.warning("run_triage", outcome="unauthorized")
        return _http(401, {"error": "unauthorized"})
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        request = json.loads(raw)
    except ValueError:
        return _http(400, {"error": "body must be JSON"})
    try:
        return _http(200, run_triage(request, start_sync, config.get("TRIAGE_FAIL_SAFE_LEVEL")))
    except InvalidInput as exc:
        logs.warning("run_triage", outcome="invalid_input", error_type=type(exc).__name__)
        return _http(400, {"error": str(exc)})   # names the field and rule, never the value
    except Exception as exc:  # noqa: BLE001 - logged by type only
        logs.exception("run_triage_failed", exc)
        return _http(500, {"error": "internal error"})


def handler(event: Any, context: Any = None) -> dict:
    return handle_http(event)
