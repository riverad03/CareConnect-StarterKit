"""The review API over HTTP (API Gateway HTTP API, payload format 2.0). Thin: parse, call ReviewApi, map the refusal to a status.
    GET  /reviews                      the open reviews (any holder of the reviewer role)
    GET  /reviews/by-conversation/{conversation_id}   the review for the chat the review panel is open on (reviewer role AND an agent on that conversation)
    GET  /reviews/by-workitem/{workitem_id}   the review for the workitem the panel is open on (reviewer role AND the assignee of that workitem)
    GET  /reviews/{task_id}            one review, with the evidence (protected text, shown only to a holder of the reviewer role)
    POST /reviews/{task_id}/decision   accept_value, reject_candidate, request_information or defer
The caller presents a Genesys Cloud access token as "Authorization: Bearer ...". Who they are, their roles are all decided by ReviewApi, on every call. Nothing here logs a body, a header or a token.
"""
from __future__ import annotations
import json
import re
from functools import lru_cache
from typing import Any
from careconnect_lib import logs
from investigation.review_api import ReviewDenied
STATUS = {"unauthenticated": 401, "forbidden": 403, "not_found": 404, "invalid_decision": 400, "wrong_state": 409, "expired": 410, "stale_review": 409}
_TASK = re.compile(r"^tsk_[A-Za-z0-9_-]{32}$")
_BEARER = re.compile(r"^Bearer ([^\s]{1,4096})$")
MAX_BODY = 8192
def _reply(status: int, body: Any) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"}, "body": json.dumps(body)}
def _token(event: dict) -> str:
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    match = _BEARER.match(headers.get("authorization") or "")
    return match.group(1) if match else ""
def handle(event: Any, api: Any) -> dict:
    """event is an API Gateway HTTP API (2.0) event; api is a ReviewApi."""
    if not isinstance(event, dict):
        return _reply(400, {"error": "invalid_request"})
    http = (event.get("requestContext") or {}).get("http") or {}
    method, path = http.get("method", ""), (event.get("rawPath") or "").rstrip("/")
    token = _token(event)
    try:
        if method == "GET" and path == "/reviews":
            return _reply(200, {"reviews": api.list_open(token)})
        chat = re.match(r"^/reviews/by-conversation/([^/]+)$", path)
        if chat:
            return _reply(200, api.by_conversation(token, chat.group(1))) if method == "GET" else _reply(404, {"error": "not_found"})
        item = re.match(r"^/reviews/by-workitem/([^/]+)$", path)
        if item:
            return _reply(200, api.by_workitem(token, item.group(1))) if method == "GET" else _reply(404, {"error": "not_found"})
        match = re.match(r"^/reviews/([^/]+)(/decision)?$", path)
        if not match or not _TASK.match(match.group(1)):
            return _reply(404, {"error": "not_found"})
        task_id = match.group(1)
        if method == "GET" and not match.group(2):
            return _reply(200, api.view(token, task_id))
        if method == "POST" and match.group(2):
            raw = event.get("body") or ""
            if event.get("isBase64Encoded") or len(raw) > MAX_BODY:
                return _reply(400, {"error": "invalid_decision"})
            try:
                decision = json.loads(raw)
            except ValueError:
                return _reply(400, {"error": "invalid_decision"})
            return _reply(200, api.decide(token, task_id, decision))
        return _reply(404, {"error": "not_found"})
    except ReviewDenied as denied:
        return _reply(STATUS.get(denied.code, 403), {"error": denied.code})
    except Exception as exc:                             # never echo what went wrong: it may hold a patient's words
        logs.warning("review_api", outcome="error", error_type=type(exc).__name__)
        return _reply(500, {"error": "unavailable"})
@lru_cache(maxsize=1)
def _api():
    from investigation import wiring
    return wiring.build().api
def handler(event, context=None):
    return handle(event, _api())
