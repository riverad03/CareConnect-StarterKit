"""Lambda entry points for the EHR data actions.

Genesys Cloud calls these through AWS Lambda data actions. Each data action's
request template wraps the action input with the operation name:

    {"operation": "verify_patient", "input": { ...action input... }}

Two functions, so writes can be switched off at the IAM layer:
    read_handler   verify_patient, get_patient_context, list_active_medications, list_available_slots,
                   list_diagnostic_reports,
                   get_coverage_summary, get_coverage_facts_v2 and get_coverage_facts_for_subject (direct AWS invocation only, for module 04)
    write_handler  prepare_medication_request, prepare_appointment, prepare_case,
                   prepare_communication_request, confirm_change,
                   record_coverage_check (direct AWS invocation only, for module 04)

Operations in operations.DIRECT_ONLY_OPERATIONS are refused over HTTPS.

Every call: validate input against the operation's schema -> run the
operation -> drop any field not in the output schema -> log safe fields only.
Invalid input raises, which Genesys reports as a data action failure.
"""

from __future__ import annotations

import base64
import hmac
import json
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, filter_to_schema, validate

from . import operations
from .backends.factory import make_backend

logs.register_safe_fields("operation")
logs.set_context(module="08-ehr-data")


class UnknownOperation(ValueError):
    pass


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    # Lambda package: /var/task/ehr/handler.py -> /var/task/schemas
    # Module folder:  src/ehr/handler.py       -> schemas/
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=None)
def schema(operation: str, direction: str) -> dict:
    return json.loads((_schemas_dir() / f"{operation}.{direction}.schema.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _runtime() -> tuple[Any, operations.Settings]:
    settings = operations.Settings.from_config(json.loads(config.get("EHR_CONFIG")))
    # ehr.backend picks where clinical records live. Control state (sessions,
    # confirmations, guards) stays in the DynamoDB table on every backend.
    backend = make_backend(
        config.get("EHR_BACKEND", "dynamodb"),
        config.get("EHR_TABLE"),
        base_url=config.get("FHIR_BASE_URL", "") or None,
        id_prefix=config.get("FHIR_ID_PREFIX", ""),
        token_secret_arn=config.get("FHIR_CREDENTIALS_ARN", "") or None,
    )
    sink_function = config.get("CASE_SINK_FUNCTION", "")
    if sink_function:
        settings.case_sink = _lambda_case_sink(sink_function)
    return backend, settings


class CaseSinkFailed(RuntimeError):
    """The case connector didn't open the case. The message is safe to log (no request content)."""


def _lambda_case_sink(function_name: str) -> Callable[[dict], str]:
    """Open a benefits case through a connector function (for example connectors/servicenow).

    The request holds labels, the determination and IDs only; see
    operations._open_external_case. The connector returns {"case_number": ...}.
    """
    import boto3

    client = boto3.client("lambda")

    def open_case(request: dict) -> str:
        response = client.invoke(FunctionName=function_name, Payload=json.dumps(request).encode())
        if response.get("FunctionError"):
            raise CaseSinkFailed("case connector returned an error")
        number = json.loads(response["Payload"].read() or b"{}").get("case_number")
        if not isinstance(number, str) or not number:
            raise CaseSinkFailed("case connector returned no case number")
        return number

    return open_case


def _split(event: Any) -> tuple[str, dict]:
    if not isinstance(event, dict) or not isinstance(event.get("operation"), str):
        raise InvalidInput("operation: required")
    payload = event.get("input")
    if payload is None:
        # Also accept the flat form {"operation": ..., <fields>} in case the
        # request template can't nest the raw input.
        payload = {k: v for k, v in event.items() if k != "operation"}
    if not isinstance(payload, dict):
        raise InvalidInput("input: type")
    return event["operation"], payload


def dispatch(event: Any, allowed: dict[str, Callable], backend=None, settings=None,
             now: Optional[datetime] = None) -> dict:
    started = time.monotonic()
    operation = None
    try:
        operation, payload = _split(event)
        if operation not in allowed:
            raise UnknownOperation("operation: not served by this function")
        validate(schema(operation, "input"), payload)
        if backend is None or settings is None:
            backend, settings = _runtime()
        result = allowed[operation](payload, backend, settings, now or datetime.now(timezone.utc))
        output = filter_to_schema(schema(operation, "output"), result)
        validate(schema(operation, "output"), output)
    except (InvalidInput, UnknownOperation) as exc:
        logs.warning("ehr_operation", operation=operation, outcome="invalid_input", error_type=type(exc).__name__,
                     duration_ms=round((time.monotonic() - started) * 1000))
        raise
    except Exception as exc:
        logs.exception("ehr_operation_failed", exc, operation=operation,
                       duration_ms=round((time.monotonic() - started) * 1000))
        raise
    logs.info(
        "ehr_operation", operation=operation, outcome=output.get("status"), reason_code=output.get("reason_code"),
        patient_ref=output.get("patient_ref") or payload.get("patient_ref"),
        duration_ms=round((time.monotonic() - started) * 1000),
    )
    return output


# --------------------------------------------------------------------------- HTTPS (web_services transport)
#
# With the web_services transport, Genesys Cloud's Web Services Data Actions
# call API Gateway, which passes an HTTP API (payload 2.0) event. The function
# checks the shared API key before doing anything else, then runs the same
# dispatch as a direct Lambda invocation.

API_KEY_HEADER = "x-careconnect-key"
_API_KEY_TTL_SECONDS = 300
_api_key_cache: dict[str, Any] = {"value": None, "loaded_at": 0.0}


def _expected_api_key() -> str:
    """The shared key from Secrets Manager, cached briefly so rotation takes effect within minutes."""
    now = time.monotonic()
    if _api_key_cache["value"] is None or now - _api_key_cache["loaded_at"] > _API_KEY_TTL_SECONDS:
        import boto3

        secret_arn = config.get("EHR_API_KEY_SECRET_ARN")
        value = boto3.client("secretsmanager").get_secret_value(SecretId=secret_arn)["SecretString"]
        _api_key_cache.update(value=value, loaded_at=now)
    return _api_key_cache["value"]


def _http(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def is_http_event(event: Any) -> bool:
    return isinstance(event, dict) and "requestContext" in event and "headers" in event


def handle_http(event: dict, allowed: dict[str, Callable], **kwargs: Any) -> dict:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    supplied = headers.get(API_KEY_HEADER, "")
    if not supplied or not hmac.compare_digest(supplied.encode(), _expected_api_key().encode()):
        logs.warning("ehr_request_rejected", outcome="unauthorized")
        return _http(401, {"error": "unauthorized"})
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        payload = json.loads(raw)
    except ValueError:
        return _http(400, {"error": "body must be JSON"})
    try:
        return _http(200, dispatch(payload, allowed, **kwargs))
    except (InvalidInput, UnknownOperation) as exc:
        # The message names the field and rule, never the value.
        return _http(400, {"error": str(exc)})
    except Exception:  # noqa: BLE001 - details are in the safe log record from dispatch
        return _http(500, {"error": "internal error"})


def _entry(event: Any, allowed: dict[str, Callable]) -> dict:
    if is_http_event(event):
        # Minimum necessary: the shared-key HTTPS API serves only what Genesys Cloud's data actions use.
        return handle_http(event, {k: v for k, v in allowed.items() if k not in operations.DIRECT_ONLY_OPERATIONS})
    return dispatch(event, allowed)


def read_handler(event: Any, context: Any = None) -> dict:
    return _entry(event, operations.READ_OPERATIONS)


def write_handler(event: Any, context: Any = None) -> dict:
    return _entry(event, operations.WRITE_OPERATIONS)


def followup_handler(event: Any, context: Any = None) -> dict:
    """Follow-up grants for module 10. Direct Lambda invocation only: HTTPS events are refused."""
    if is_http_event(event):
        logs.warning("ehr_request_rejected", outcome="http_not_allowed")
        return _http(403, {"error": "forbidden"})
    return dispatch(event, operations.FOLLOWUP_OPERATIONS)
