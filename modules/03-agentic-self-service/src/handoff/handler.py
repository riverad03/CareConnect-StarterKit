"""Lambda entry point for the AVA's request_handoff data action.

Genesys Cloud's Web Services data action POSTs {conversation_id, patient_ref,
category, summary} with the shared key in x-careconnect-key. The function:
    1. checks the key (constant-time compare against Secrets Manager)
    2. checks the category is one of the scenario's handoff categories
    3. maps it to a module 01 queue key (red_flag -> the nurses, others -> the default)
    4. writes careconnect.handoff_route, _category and _summary to the
       conversation's customer participant (Platform API)
    5. returns {status: ok, route}

This is where Genesys Cloud and AWS meet: AWS writes back into Genesys Cloud,
and the calling flow reads the route after the AVA exits and transfers there.
The summary goes only to Genesys Cloud, for the person who takes over. It's
never stored or logged here.
"""

from __future__ import annotations

import base64
import hmac
import json
import time
import urllib.parse
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, validate
from careconnect_lib.genesys import GenesysClient

logs.register_safe_fields("category", "route")
logs.set_context(module="03-agentic-self-service")

API_KEY_HEADER = "x-careconnect-key"
_API_KEY_TTL_SECONDS = 300
_api_key_cache: dict[str, Any] = {"value": None, "loaded_at": 0.0}
REQUIRED_CATEGORY = "red_flag"


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_schemas_dir() / f"{name}.schema.json").read_text(encoding="utf-8"))


@dataclass
class Runtime:
    categories: list[str]
    routes: dict[str, str]                 # category -> queue key, plus "default"
    set_attributes: Callable[[str, dict[str, str]], None]   # (conversation_id, attributes)


def route_for(category: str, routes: dict[str, str]) -> str:
    return routes.get(category) or routes["default"]


def handoff(request: dict, rt: Runtime) -> dict:
    validate(schema("request_handoff.input"), request)
    if request["category"] not in rt.categories:
        raise InvalidInput("category: not one of the scenario's handoff categories")
    route = route_for(request["category"], rt.routes)
    rt.set_attributes(request["conversation_id"], {
        "careconnect.handoff_route": route,
        "careconnect.handoff_category": request["category"],
        "careconnect.handoff_summary": request["summary"],
    })
    result = {"status": "ok", "route": route}
    validate(schema("request_handoff.output"), result)
    logs.info("handoff", outcome="ok", conversation_id=request["conversation_id"], patient_ref=request["patient_ref"],
              category=request["category"], route=route)
    return result


# ----------------------------------------------------------------- Genesys Cloud

def participant_writer(client: GenesysClient) -> Callable[[str, dict[str, str]], None]:
    def write(conversation_id: str, attributes: dict[str, str]) -> None:
        conv_path = f"/api/v2/conversations/{urllib.parse.quote(conversation_id)}"
        conversation = client.get(conv_path, operation="get_conversation") or {}
        customer = next((p for p in conversation.get("participants", []) if p.get("purpose") in ("customer", "external")), None)
        if customer is None:
            raise RuntimeError("no customer participant on the conversation")
        client.request("PATCH", f"{conv_path}/participants/{urllib.parse.quote(customer['id'])}/attributes",
                       {"attributes": attributes}, operation="set_participant_data")
    return write


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    cfg = json.loads(config.get("HANDOFF_CONFIG"))
    return Runtime(categories=list(cfg["categories"]), routes=dict(cfg["routes"]),
                   set_attributes=participant_writer(GenesysClient(cfg["genesys_region"], cfg["genesys_credentials"])))


# ----------------------------------------------------------------- HTTP (API Gateway, payload 2.0)

def _expected_api_key() -> str:
    now = time.monotonic()
    if _api_key_cache["value"] is None or now - _api_key_cache["loaded_at"] > _API_KEY_TTL_SECONDS:
        import boto3

        value = boto3.client("secretsmanager").get_secret_value(SecretId=config.get("HANDOFF_API_KEY_SECRET_ARN"))["SecretString"]
        _api_key_cache.update(value=value, loaded_at=now)
    return _api_key_cache["value"]


def _http(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def handle_http(event: dict, rt_factory: Callable[[], Runtime] = _runtime,
                expected_key: Callable[[], str] = _expected_api_key) -> dict:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    supplied = headers.get(API_KEY_HEADER, "")
    if not supplied or not hmac.compare_digest(supplied.encode(), expected_key().encode()):
        logs.warning("handoff", outcome="unauthorized")
        return _http(401, {"error": "unauthorized"})
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    try:
        request = json.loads(raw)
    except ValueError:
        return _http(400, {"error": "body must be JSON"})
    try:
        return _http(200, handoff(request, rt_factory()))
    except InvalidInput as exc:
        logs.warning("handoff", outcome="invalid_input", error_type=type(exc).__name__)
        return _http(400, {"error": str(exc)})   # names the field and rule, never the value
    except Exception as exc:  # noqa: BLE001 - logged by type only
        logs.exception("handoff_failed", exc)
        return _http(500, {"error": "internal error"})


def handler(event: Any, context: Any = None) -> dict:
    return handle_http(event)
