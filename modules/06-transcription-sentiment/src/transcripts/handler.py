"""Lambda entry point: one Genesys Cloud transcription event in, insights out.

EventBridge delivers the event body (`detail.eventBody`, see infra/eventbridge.tf):

    status event   SESSION_ONGOING -> record the call's start
                   SESSION_ENDED   -> publish CallEnded once, with the call's sentiment
    transcript     for each final utterance:
                     1. CareConnect calls only (participant data, cached per conversation)
                     2. sentiment (patient) and clinical entities (both), in parallel
                     3. store text + insights once (duplicate deliveries stop here)
                     4. publish UtteranceAnalyzed (IDs and scores, no text)

This is where Genesys Cloud's transcript meets AWS's language services.
Nothing here logs transcript or entity text.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, validate
from careconnect_lib.genesys import GenesysClient

from .analysis import Analyzer
from .store import TranscriptStore, call_sentiment

logs.register_safe_fields("utterance_id", "channel", "offset_ms", "sentiment_label", "sentiment_score",
                          "entity_counts", "utterances", "call_sentiment", "careconnect")
logs.set_context(module="06-transcription-sentiment")

MARKER_KEY = "careconnect.journey_step"   # set by module 01 on every CareConnect conversation
CHANNELS = {"EXTERNAL": "patient", "INTERNAL": "nurse"}
SOURCE = "careconnect.transcripts"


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
    store: TranscriptStore
    analyzer: Analyzer
    genesys: Any                                   # get_participant_attributes(...)
    put_events: Callable[[list[dict]], dict]
    bus: str
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    import boto3
    from botocore.config import Config

    cfg = json.loads(config.get("TRANSCRIPTS_CONFIG"))
    quick = Config(connect_timeout=2, read_timeout=3, retries={"max_attempts": 2, "mode": "standard"})
    events = boto3.client("events")
    return Runtime(
        store=TranscriptStore(config.get("TRANSCRIPTS_TABLE"), ttl_hours=int(cfg.get("retention_hours", 24))),
        analyzer=Analyzer(boto3.client("comprehend", config=quick), boto3.client("comprehendmedical", config=quick),
                          min_confidence=float(cfg.get("min_entity_confidence", 0.6))),
        genesys=GenesysClient(cfg["genesys_region"], cfg["genesys_credentials"]),
        put_events=lambda entries: events.put_events(Entries=entries),
        bus=cfg["insights_bus"],
    )


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _publish(rt: Runtime, detail_type: str, detail: dict, schema_name: str) -> None:
    validate(schema(schema_name), detail)   # the contract: IDs and scores only leave this function
    r = rt.put_events([{"Source": SOURCE, "DetailType": detail_type, "EventBusName": rt.bus, "Detail": json.dumps(detail)}])
    if r.get("FailedEntryCount"):
        raise RuntimeError(f"PutEvents rejected {detail_type}")


def _is_careconnect(rt: Runtime, conversation_id: str) -> bool:
    known = rt.store.is_careconnect(conversation_id)
    if known is not None:
        return known
    found = rt.genesys.get_participant_attributes(conversation_id, [MARKER_KEY])
    answer = bool(found.get(MARKER_KEY))
    rt.store.remember(conversation_id, answer)
    return answer


def _utterance(rt: Runtime, conv: str, t: dict) -> str:
    alt = (t.get("alternatives") or [{}])[0]
    text = (alt.get("transcript") or "").strip()
    if not text:
        return "empty"
    utterance_id, offset = t["utteranceId"], int(alt.get("offsetMs", 0))
    channel = CHANNELS.get(t.get("channel", ""), "unknown")
    ids = {"conversation_id": conv, "utterance_id": utterance_id, "channel": channel, "offset_ms": offset}
    started = time.monotonic()
    if rt.store.is_published(conv, offset, utterance_id):   # duplicate delivery: no Comprehend calls
        logs.info("utterance", outcome="duplicate", **ids)
        return "duplicate"

    insight = rt.analyzer.analyze(text, patient=channel == "patient")
    stored = rt.store.put_utterance(conv, offset, utterance_id, {
        "channel": channel, "text": text, "confidence": float(alt.get("confidence", 0.0)),
        "sentiment": insight.sentiment, "entities": insight.entities, "truncated": insight.truncated})
    if not stored and rt.store.is_published(conv, offset, utterance_id):
        logs.info("utterance", outcome="duplicate", **ids)
        return "duplicate"
    totals = rt.store.add_utterance_to_call(conv, insight.sentiment) if stored else {}
    rolling = call_sentiment(totals) if totals else None

    detail = {"schema_version": "1", "conversation_id": conv, "utterance_id": utterance_id, "channel": channel,
              "offset_ms": offset, "entity_counts": insight.entity_counts(), "analyzed_at": _iso(rt.now())}
    if insight.sentiment:
        label = insight.sentiment["label"]
        detail["sentiment"] = {"label": label, "score": insight.sentiment["scores"].get(label.lower(), 0.0)}
    if rolling:
        detail["call_sentiment"] = {"label": rolling["label"], "score": rolling["score"]}
    _publish(rt, "UtteranceAnalyzed", detail, "utterance_analyzed")
    rt.store.mark_published(conv, offset, utterance_id)
    logs.info("utterance", outcome="analyzed", sentiment_label=(detail.get("sentiment") or {}).get("label"),
              entity_counts=json.dumps(detail["entity_counts"], sort_keys=True),
              duration_ms=round((time.monotonic() - started) * 1000), **ids)
    return "analyzed"


def _status(rt: Runtime, conv: str, status: str) -> str:
    at = _iso(rt.now())
    if status == "SESSION_ONGOING":
        rt.store.start_call(conv, at)
        return "started"
    if status == "SESSION_ENDED":
        totals = rt.store.end_call(conv, at)
        if totals is None:
            return "duplicate"
        detail = {"schema_version": "1", "conversation_id": conv, "utterances": int(totals.get("utterances", {}).get("N", "0")),
                  "ended_at": at}
        rolling = call_sentiment(totals)
        if rolling:
            detail["call_sentiment"] = {"label": rolling["label"], "score": rolling["score"]}
        _publish(rt, "CallEnded", detail, "call_ended")
        logs.info("call", outcome="ended", conversation_id=conv, utterances=detail["utterances"],
                  call_sentiment=(rolling or {}).get("label"))
        return "ended"
    return "ignored"


def process(event: Any, rt: Runtime) -> dict:
    body = event.get("detail", {}).get("eventBody", event) if isinstance(event, dict) and "detail" in event else event
    try:
        validate(schema("transcription_event"), body)
    except InvalidInput as exc:
        logs.warning("transcript_event", outcome="invalid_event", error_type=type(exc).__name__)
        return {"outcome": "invalid_event"}
    conv = body["conversationId"]
    if not _is_careconnect(rt, conv):
        logs.info("transcript_event", outcome="not_careconnect", conversation_id=conv)
        return {"outcome": "not_careconnect"}

    outcomes = []
    status = (body.get("status") or {}).get("status")
    for t in body.get("transcripts") or []:
        if t.get("isFinal"):
            outcomes.append(_utterance(rt, conv, t))
    if status:
        outcomes.append(_status(rt, conv, status))
    return {"outcome": outcomes[0] if len(outcomes) == 1 else outcomes or "ignored"}


def handler(event: Any, context: Any = None) -> dict:
    try:
        return process(event, _runtime())
    except Exception as exc:
        logs.exception("transcript_event_failed", exc)
        raise
