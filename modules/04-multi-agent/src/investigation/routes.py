"""The version 2 routes' switch and error mapping. Version 1's route never comes here.
Off (the default): a route answers as if it didn't exist (404) and nothing else runs: no module 08 call, no agent call, no
record, no store. On: the body is read and handed to check_v2 or result_v2.
Errors map the way version 1's do: a bad body or a bad request is a 400 that names the field and the rule and never the value;
anything unexpected is a 500 that says nothing, and the log line holds the exception's class name only.
"""
from __future__ import annotations
import json
from typing import Any, Callable
from careconnect_lib import logs
from careconnect_lib.contracts import InvalidInput
from . import observability  # noqa: F401  (registers the investigation log fields)
from .bridge_v2 import Context, check_v2, result_v2
from .settings import Settings
CHECK_ROUTE = "POST /v2/prior-auth"
RESULT_ROUTE = "POST /v2/prior-auth/result"
ROUTES = {CHECK_ROUTE: check_v2, RESULT_ROUTE: result_v2}
def dispatch(route_key: str, raw_body: str, settings: Settings, context_factory: Callable[[], Context]) -> tuple[int, dict]:
    """(HTTP status, body)."""
    if not settings.enabled or route_key not in ROUTES:
        return 404, {"error": "not found"}
    try:
        request = json.loads(raw_body or "")
    except ValueError:
        return 400, {"error": "body must be JSON"}
    try:
        return 200, ROUTES[route_key](request, context_factory())
    except InvalidInput as exc:
        logs.warning("pa_bridge", outcome="invalid_input", error_type=type(exc).__name__)
        return 400, {"error": str(exc)}                                     # names the field and rule, never the value
    except Exception as exc:     # noqa: BLE001 - class name only
        logs.exception("pa_bridge_failed", exc)
        return 500, {"error": "internal error"}
