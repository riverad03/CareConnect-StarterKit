"""Lambda entry point for the WebSocket API: $connect, subscribe, $disconnect, $default.

Browsers can't send an Authorization header on a WebSocket, and a token in the
URL would land in logs. So the app connects, then sends
{"action": "subscribe", "conversation_id", "token"}. Only after Genesys Cloud
confirms the token's user is an agent on that conversation does the
connection get anything: first the backlog, then live updates (push.py).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable

from careconnect_lib import logs
from careconnect_lib.contracts import InvalidInput, validate

from .common import (Connections, Gone, Readers, api_closer, api_sender, backlog_messages, checked, schema, settings)
from .genesys_user import NotAllowed, agent_on_conversation


@dataclass
class Runtime:
    connections: Connections
    readers: Readers
    send: Callable[[str, bytes], None]
    close: Callable[[str], None]
    check: Callable[[str, str], str]          # (token, conversation_id) -> user_id, or raises NotAllowed


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    import boto3

    cfg = settings()
    dynamodb = boto3.client("dynamodb")
    return Runtime(
        connections=Connections(cfg["connections_table"], dynamodb),
        readers=Readers(cfg["transcript_table"], cfg["assist_table"], dynamodb),
        send=api_sender(cfg["management_endpoint"]), close=api_closer(cfg["management_endpoint"]),
        check=lambda token, conv: agent_on_conversation(cfg["genesys_api_domain"], token, conv),
    )


def _error(rt: Runtime, connection_id: str, code: str, close: bool) -> dict:
    try:
        rt.send(connection_id, checked({"type": "error", "code": code}))
    except Gone:
        pass
    if close:
        rt.close(connection_id)
    return {"statusCode": 200}


def subscribe(rt: Runtime, connection_id: str, body: str) -> dict:
    started = time.monotonic()
    try:
        request = json.loads(body or "{}")
        validate(schema("ws_subscribe"), request)
    except (ValueError, InvalidInput) as exc:
        logs.warning("subscribe", outcome="invalid_request", connection_id=connection_id, error_type=type(exc).__name__)
        return _error(rt, connection_id, "invalid_request", close=True)
    conv = request["conversation_id"]
    try:
        user_id = rt.check(request.pop("token"), conv)
    except NotAllowed as exc:
        logs.warning("subscribe", outcome=exc.code, connection_id=connection_id, conversation_id=conv)
        return _error(rt, connection_id, exc.code, close=True)
    rt.connections.subscribe(connection_id, conv, user_id)
    messages = backlog_messages(conv, rt.readers.backlog(conv))
    try:
        for m in messages:
            rt.send(connection_id, checked(m))
    except Gone:
        rt.connections.closed(connection_id)
        return {"statusCode": 200}
    logs.info("subscribe", outcome="subscribed", connection_id=connection_id, conversation_id=conv, user_id=user_id,
              parts=len(messages), duration_ms=round((time.monotonic() - started) * 1000))
    return {"statusCode": 200}


def handle(event: dict, rt: Runtime) -> dict:
    ctx = event.get("requestContext", {})
    route, connection_id = ctx.get("routeKey"), ctx.get("connectionId", "")
    if route == "$connect":
        rt.connections.opened(connection_id)
        logs.info("connect", outcome="opened", connection_id=connection_id)
        return {"statusCode": 200}
    if route == "$disconnect":
        rt.connections.closed(connection_id)
        logs.info("disconnect", outcome="closed", connection_id=connection_id)
        return {"statusCode": 200}
    if route == "subscribe":
        return subscribe(rt, connection_id, event.get("body", ""))
    logs.info("message", outcome="unknown_action", connection_id=connection_id)
    return _error(rt, connection_id, "unknown_action", close=False)


def handler(event: Any, context: Any = None) -> dict:
    try:
        return handle(event, _runtime())
    except Exception as exc:
        logs.exception("socket_failed", exc)
        raise
