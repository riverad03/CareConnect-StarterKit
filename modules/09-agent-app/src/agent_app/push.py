"""Lambda entry point: modules 06 and 07's events in, WebSocket updates out.

EventBridge delivers the whole event (detail-type tells which). For each event:
    1. find the connections subscribed to the conversation (none: stop, read nothing)
    2. read the text from module 06's or 07's table (the events carry IDs only)
    3. send the update to each connection; forget connections that are gone
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable, Optional

from careconnect_lib import logs

from .common import Connections, Gone, Readers, api_sender, checked, settings


@dataclass
class Runtime:
    connections: Connections
    readers: Readers
    send: Callable[[str, bytes], None]


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    import boto3

    cfg = settings()
    dynamodb = boto3.client("dynamodb")
    return Runtime(connections=Connections(cfg["connections_table"], dynamodb),
                   readers=Readers(cfg["transcript_table"], cfg["assist_table"], dynamodb),
                   send=api_sender(cfg["management_endpoint"]))


def message_for(detail_type: str, detail: dict, readers: Readers) -> Optional[dict]:
    conv = detail["conversation_id"]
    if detail_type == "UtteranceAnalyzed":
        utterance = readers.utterance(conv, int(detail["offset_ms"]), detail["utterance_id"])
        if utterance is None:
            return None
        m = {"type": "utterance", "conversation_id": conv, "utterance": utterance}
        if detail.get("call_sentiment"):
            m["call_sentiment"] = detail["call_sentiment"]
        return m
    if detail_type == "CallEnded":
        m = {"type": "call_ended", "conversation_id": conv}
        if detail.get("call_sentiment"):
            m["call_sentiment"] = detail["call_sentiment"]
        return m
    if detail_type == "AssistSuggested":
        found = readers.suggestion_set(conv, detail["set_id"])
        return {"type": "suggestions", "conversation_id": conv, "set": found} if found else None
    if detail_type == "CallSummarized":
        found = readers.summary(conv)
        return {"type": "summary", "conversation_id": conv, "summary": found} if found else None
    return None


def process(event: dict, rt: Runtime) -> dict:
    started = time.monotonic()
    detail_type, detail = event.get("detail-type", ""), event.get("detail") or {}
    conv = detail.get("conversation_id")
    if not conv:
        return {"outcome": "ignored"}
    recipients = rt.connections.subscribers(conv)
    if not recipients:
        return {"outcome": "no_subscribers"}
    message = message_for(detail_type, detail, rt.readers)
    if message is None:
        logs.info("push", outcome="not_found", conversation_id=conv, detail_type=detail_type)
        return {"outcome": "not_found"}
    data = checked(message)
    gone = 0
    for connection_id in recipients:
        try:
            rt.send(connection_id, data)
        except Gone:
            gone += 1
            rt.connections.closed(connection_id)
    logs.info("push", outcome="sent", conversation_id=conv, message_type=message["type"], detail_type=detail_type,
              set_id=detail.get("set_id"), utterance_id=detail.get("utterance_id"), recipients=len(recipients) - gone,
              gone=gone, duration_ms=round((time.monotonic() - started) * 1000))
    return {"outcome": "sent"}


def handler(event: Any, context: Any = None) -> dict:
    try:
        return process(event, _runtime())
    except Exception as exc:
        logs.exception("push_failed", exc)
        raise
