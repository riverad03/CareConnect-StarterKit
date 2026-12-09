"""Lambda entry point: the draft call summary after a call ends.

Input: an SQS message holding module 06's CallEnded detail. The queue delays it
15 s, because the last utterances can be stored just after CallEnded. Steps:
    1. claim the summary once (duplicate deliveries stop here)
    2. read the whole call from module 06's transcript table
    3. one governed model call (module 12's PHI guardrail + AI audit record)
    4. keep the scenario's sections; store the text; publish CallSummarized (IDs only)

The summary is an AI-generated draft for the nurse to review. It stays in AWS:
module 09 shows it, and nothing AI-written goes into Genesys Cloud without a
person. The same function answers E10/E9 harness requests (nothing stored).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Callable, Optional

from careconnect_lib import logs
from careconnect_lib.contracts import InvalidInput, validate

from .common import (AssistStore, Scenario, TranscriptReader, iso, packaged_scenario, parse_json_object, publish,
                     request_lines, schema, settings, transcript_lines, utc_now)

PURPOSE = "call_summary"
MAX_TRANSCRIPT_CHARS = 12_000
HEAD_SHARE = 0.3          # of a truncated call, keep the first 30% and the last 70%
MAX_SECTION_CHARS = 600
MAX_FOLLOW_UPS = 5
NOT_DISCUSSED = "Not discussed"
GAP = "[... middle of the call left out ...]"


@dataclass
class Runtime:
    reader: TranscriptReader
    store: AssistStore
    model: Any
    put_events: Callable[[list[dict]], dict]
    bus: str
    scenario: Scenario
    ai_label: str
    now: Callable[[], datetime] = utc_now


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    import boto3
    from botocore.config import Config
    from careconnect_lib.bedrock import GovernedModel

    cfg = settings()
    dynamodb = boto3.client("dynamodb")
    events = boto3.client("events")
    return Runtime(
        reader=TranscriptReader(cfg["transcript_table"], dynamodb),
        store=AssistStore(cfg["assist_table"], dynamodb, ttl_hours=int(cfg.get("retention_hours", 24))),
        model=GovernedModel.from_env(client=boto3.client("bedrock-runtime", config=Config(read_timeout=30, retries={"max_attempts": 2}))),
        put_events=lambda entries: events.put_events(Entries=entries),
        bus=cfg["assist_bus"], scenario=packaged_scenario(), ai_label=cfg["summary_label"],
    )


# ----------------------------------------------------------------- the steps (pure)

def fit(lines: list[str], limit: int = MAX_TRANSCRIPT_CHARS) -> tuple[list[str], bool]:
    """Keep the start and the end of a long call, with a marked gap."""
    if sum(len(line) + 1 for line in lines) <= limit:
        return lines, False
    head_budget, tail_budget = int(limit * HEAD_SHARE), limit - int(limit * HEAD_SHARE) - len(GAP)
    head, used = [], 0
    for line in lines:
        if used + len(line) + 1 > head_budget:
            break
        head.append(line)
        used += len(line) + 1
    tail, used = [], 0
    for line in reversed(lines[len(head):]):
        if used + len(line) + 1 > tail_budget:
            break
        tail.insert(0, line)
        used += len(line) + 1
    return head + [GAP] + tail, True


def prompt(lines: list[str]) -> str:
    return "<transcript>\n" + "\n".join(lines) + "\n</transcript>\n\nDraft the after-call note. JSON only."


def sections_from(answer: Optional[dict], scenario: Scenario) -> Optional[dict]:
    """The scenario's sections, in order. Missing ones read "Not discussed". None if the answer isn't usable."""
    if answer is None:
        return None
    out: dict[str, Any] = {}
    for section in scenario.summary_sections:
        value = answer.get(section["key"])
        if isinstance(value, list):
            items = [" ".join(str(v).split())[:MAX_SECTION_CHARS] for v in value if str(v).strip()][:MAX_FOLLOW_UPS]
            out[section["key"]] = items or NOT_DISCUSSED
        elif isinstance(value, str) and value.strip():
            out[section["key"]] = " ".join(value.split())[:MAX_SECTION_CHARS]
        else:
            out[section["key"]] = NOT_DISCUSSED
    if all(v == NOT_DISCUSSED for v in out.values()):
        return None
    return out


def follow_up_count(sections: dict) -> int:
    return sum(len(v) for v in sections.values() if isinstance(v, list))


@dataclass
class Outcome:
    sections: Optional[dict]
    guardrail: str
    record_id: Optional[str]
    truncated: bool
    blocked_text: str = ""


def summarize(rt: Runtime, lines: list[str], conversation_id: Optional[str]) -> Outcome:
    kept, truncated = fit(lines)
    result = rt.model.converse(purpose=PURPOSE, system=rt.scenario.summary_system, max_tokens=700, temperature=0.1,
                               messages=[{"role": "user", "text": prompt(kept)}], conversation_id=conversation_id)
    if result.outcome == "blocked":
        return Outcome(None, result.guardrail, result.record_id, truncated, blocked_text=result.text)
    return Outcome(sections_from(parse_json_object(result.text), rt.scenario), result.guardrail, result.record_id, truncated)


# ----------------------------------------------------------------- live calls

def on_call_ended(detail: dict, rt: Runtime) -> dict:
    started = time.monotonic()
    validate(schema("call_ended"), detail)
    conv = detail["conversation_id"]
    if not rt.store.claim_summary(conv):
        logs.info("summarize", outcome="duplicate", conversation_id=conv)
        return {"outcome": "duplicate"}
    try:
        call = rt.reader.whole_call(conv)
        if not any(u.channel == "patient" and u.text for u in call):
            rt.store.finish_summary(conv, {"status": "unavailable", "guardrail": "none", "truncated": False, "ai_label": rt.ai_label})
            logs.info("summarize", outcome="empty_call", conversation_id=conv, utterances=len(call))
            return {"outcome": "empty_call"}
        out = summarize(rt, transcript_lines(call), conv)
        status = "ready" if out.sections else "unavailable"
        rt.store.finish_summary(conv, {"status": status, "sections": out.sections, "guardrail": out.guardrail,
                                       "truncated": out.truncated, "ai_label": rt.ai_label, "record_id": out.record_id})
    except Exception:
        rt.store.release_summary(conv)   # let the queue's retry try again
        raise
    sections = list((out.sections or {}).keys())
    publish(rt.put_events, rt.bus, "CallSummarized", "call_summarized", {
        "schema_version": "1", "conversation_id": conv, "status": status, "sections": sections,
        "follow_up_count": follow_up_count(out.sections or {}), "guardrail": out.guardrail, "truncated": out.truncated,
        "ai_generated": True, "created_at": iso(rt.now())})
    logs.info("summarize", outcome=status, conversation_id=conv, utterances=len(call), guardrail=out.guardrail,
              truncated=out.truncated, record_id=out.record_id, sections=len(sections),
              duration_ms=round((time.monotonic() - started) * 1000))
    return {"outcome": status}


# ----------------------------------------------------------------- harness requests (E10, E9)

def render(sections: dict, scenario: Scenario) -> str:
    labels = {s["key"]: s["label"] for s in scenario.summary_sections}
    parts = []
    for key, value in sections.items():
        body = "\n".join(f"- {v}" for v in value) if isinstance(value, list) else value
        parts.append(f"{labels.get(key, key)}:\n{body}")
    return "\n\n".join(parts)


def on_request(request: dict, rt: Runtime) -> dict:
    validate(schema("ai_entry_point.request"), request)
    out = summarize(rt, request_lines(request.get("context", ""), request["prompt"]), request.get("conversation_id"))
    text = out.blocked_text if out.guardrail == "blocked" else render(out.sections, rt.scenario) if out.sections else ""
    response = {"text": text, "guardrail": out.guardrail, "ai_generated": True, "record_id": out.record_id}
    validate(schema("ai_entry_point.response"), response)
    logs.info("summarize_request", outcome=out.guardrail, record_id=out.record_id)
    return response


def handler(event: Any, context: Any = None) -> dict:
    try:
        rt = _runtime()
        if isinstance(event, dict) and "prompt" in event and "purpose" in event:
            return on_request(event, rt)
        results = [on_call_ended(json.loads(record["body"]), rt) for record in event.get("Records", [])]
        return {"outcome": [r["outcome"] for r in results]}
    except InvalidInput as exc:
        logs.warning("summarize", outcome="invalid_input", error_type=type(exc).__name__)
        return {"outcome": "invalid_input"}
    except Exception as exc:
        logs.exception("summarize_failed", exc)
        raise
