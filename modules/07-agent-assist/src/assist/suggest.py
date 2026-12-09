"""Lambda entry point: live suggestions for the nurse while a call is in progress.

Input (EventBridge, target input `$.detail`): module 06's UtteranceAnalyzed for a
patient utterance. Nurse utterances also arrive, only to warm the function before
the patient speaks; they are ignored. Steps:
    1. read the call's latest utterances from module 06's transcript table
    2. qualify (an entity, or enough words) and throttle (one per call per window)
    3. red flags: a plain phrase match from the scenario adds the escalation step
    4. retrieve procedure passages from the Bedrock knowledge base
    5. one governed model call (module 12's PHI guardrail + AI audit record)
    6. keep only suggestions that cite a passage that was sent
    7. store the text in the assist table; publish AssistSuggested (IDs only)

This is where the Genesys Cloud transcript meets Amazon Bedrock and the
knowledge base. The same function answers E10/E9 harness requests
(ai_entry_point.request): same prompt path, nothing stored or published.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Callable, Optional

from careconnect_lib import logs
from careconnect_lib.contracts import InvalidInput, validate

from .common import (AssistStore, Scenario, TranscriptReader, Utterance, iso, new_id, packaged_scenario, parse_json_object,
                     publish, request_lines, schema, settings, transcript_lines, utc_now)

PURPOSE = "assist_suggest"
MAX_SUGGESTIONS = 3
MAX_SUGGESTION_CHARS = 200
MIN_WORDS = 4
QUERY_ENTITY_CATEGORIES = ("MEDICATION", "MEDICAL_CONDITION")
MAX_QUERY_CHARS = 900


@dataclass(frozen=True)
class Passage:
    pid: str          # p1, p2... as shown to the model
    doc_id: str
    title: str
    text: str
    score: float


@dataclass
class Runtime:
    reader: TranscriptReader
    store: AssistStore
    retrieve: Callable[[str, int], list[dict]]   # (query, how many) -> [{"doc_id", "title", "text", "score"}]
    model: Any                                    # GovernedModel-like: converse(...) -> GovernedResult
    put_events: Callable[[list[dict]], dict]
    bus: str
    scenario: Scenario
    ai_label: str
    min_relevance: float = 0.55
    passages: int = 3
    window_ms: int = 10_000
    context_utterances: int = 6
    now: Callable[[], datetime] = utc_now


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    import boto3
    from botocore.config import Config
    from careconnect_lib.bedrock import GovernedModel

    cfg = settings()
    quick = Config(connect_timeout=2, read_timeout=5, retries={"max_attempts": 2, "mode": "standard"})
    agent = boto3.client("bedrock-agent-runtime", config=quick)
    events = boto3.client("events")
    dynamodb = boto3.client("dynamodb")

    def retrieve(query: str, n: int) -> list[dict]:
        r = agent.retrieve(knowledgeBaseId=cfg["knowledge_base_id"], retrievalQuery={"text": query},
                           retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": n}})
        return [{"doc_id": str(x.get("metadata", {}).get("doc_id", "")), "title": str(x.get("metadata", {}).get("title", "")),
                 "text": x.get("content", {}).get("text", ""), "score": float(x.get("score", 0.0))}
                for x in r.get("retrievalResults", [])]

    return Runtime(
        reader=TranscriptReader(cfg["transcript_table"], dynamodb),
        store=AssistStore(cfg["assist_table"], dynamodb, ttl_hours=int(cfg.get("retention_hours", 24))),
        retrieve=retrieve,
        model=GovernedModel.from_env(client=boto3.client("bedrock-runtime", config=Config(read_timeout=10, retries={"max_attempts": 2}))),
        put_events=lambda entries: events.put_events(Entries=entries),
        bus=cfg["assist_bus"], scenario=packaged_scenario(), ai_label=cfg["ai_label"],
        min_relevance=float(cfg.get("min_relevance", 0.55)), passages=int(cfg.get("passages", 3)),
        window_ms=int(cfg.get("suggest_window_seconds", 10)) * 1000,
    )


SDK_SERVICES = ("bedrock-agent-runtime", "bedrock-runtime", "dynamodb", "events", "logs")
SCHEMAS = ("utterance_analyzed", "ai_entry_point.request", "ai_entry_point.response")


def prime_for_snapshot() -> None:
    """SnapStart: do the slow one-time work while Lambda builds the snapshot.

    Loads the SDK, the AWS service models and endpoint rules (by creating
    unsigned clients and dropping them), the scenario and the schemas. The
    snapshot holds no credentials and no patient data: unsigned clients never
    resolve credentials, and no call is made. The real clients, credentials and
    connections are built by _runtime() on the first event after a restore, so
    each environment gets its own (and its own audit log stream name)."""
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    from careconnect_lib import bedrock  # noqa: F401  (import cost goes into the snapshot)

    packaged_scenario()
    for name in SCHEMAS:
        schema(name)
    for service in SDK_SERVICES:
        boto3.client(service, config=Config(signature_version=UNSIGNED))


if os.environ.get("AWS_LAMBDA_INITIALIZATION_TYPE") == "snap-start":
    prime_for_snapshot()


# ----------------------------------------------------------------- the steps (pure where possible)

def qualifies(u: Utterance) -> bool:
    return bool(u.entities) or len(u.text.split()) >= MIN_WORDS


def red_flag(scenario: Scenario, patient_lines: list[str]) -> bool:
    text = " ".join(patient_lines).lower().replace("’", "'")
    return any(re.search(r"(?<![\w'])" + re.escape(phrase.lower()) + r"(?![\w'])", text) for phrase in scenario.red_flags)


def query_text(latest: str, utterances: list[Utterance]) -> str:
    names = []
    for u in utterances:
        for e in u.entities:
            name = str(e.get("text", "")).strip()
            if e.get("category") in QUERY_ENTITY_CATEGORIES and name and name.lower() not in (n.lower() for n in names):
                names.append(name)
    return " ".join([latest, *names])[:MAX_QUERY_CHARS]


def passages_for(rt: Runtime, query: str) -> list[Passage]:
    kept = [r for r in rt.retrieve(query, rt.passages) if r["score"] >= rt.min_relevance and r["doc_id"] and r["text"]]
    return [Passage(f"p{i}", r["doc_id"], r["title"], r["text"], r["score"]) for i, r in enumerate(kept, start=1)]


def prompt(lines: list[str], passages: list[Passage]) -> list[dict]:
    """Message parts for the governed call. The transcript (the caller's words) is a guard
    part: the PHI guardrail checks it on input. The passages come from the scenario pack's
    knowledge base and the closing line is fixed, so they are trusted parts; this keeps the
    prompt-attack filter from reading procedure steps as an injection."""
    blocks = "\n".join(f'<passage id="{p.pid}" doc="{p.doc_id}" title="{p.title}">\n{p.text}\n</passage>' for p in passages)
    return [{"guard": "<transcript>\n" + "\n".join(lines) + "\n</transcript>"},
            {"trusted": "\n\n" + (blocks or "(no passages)") + "\n\nSuggest the nurse's next actions. JSON only."}]


def checked(answer: Optional[dict], passages: list[Passage]) -> list[dict]:
    """Keep suggestions that cite a passage that was sent; at most 3, each short."""
    by_id = {p.pid: p for p in passages}
    kept = []
    for s in (answer or {}).get("suggestions") or []:
        if not isinstance(s, dict) or not isinstance(s.get("text"), str):
            continue
        text = " ".join(s["text"].split())
        cited = [by_id[c] for c in s.get("sources") or [] if isinstance(c, str) and c in by_id]
        if not text or len(text) > MAX_SUGGESTION_CHARS or not cited:
            continue
        kept.append({"text": text, "origin": "model",
                     "sources": [{"doc_id": p.doc_id, "title": p.title, "passage": p.text[:500]} for p in cited]})
        if len(kept) == MAX_SUGGESTIONS:
            break
    return kept


def escalation(scenario: Scenario) -> dict:
    esc = scenario.red_flag_escalation
    doc = scenario.documents.get(esc["doc_id"], {})
    return {"text": esc["text"], "origin": "rule",
            "sources": [{"doc_id": esc["doc_id"], "title": doc.get("title", esc["doc_id"]), "passage": doc.get("body", "")[:500]}]}


@dataclass
class Outcome:
    suggestions: list[dict]
    guardrail: str          # none | masked | blocked | not_called
    record_id: Optional[str]
    red_flag: bool
    passages: list[Passage]
    blocked_text: str = ""
    retrieve_ms: int = 0    # time in the knowledge base call
    model_ms: int = 0       # time in the governed model call (0 when it wasn't called)


def suggest(rt: Runtime, lines: list[str], patient_lines: list[str], query: str, conversation_id: Optional[str],
            always_call_model: bool) -> Outcome:
    flag = red_flag(rt.scenario, patient_lines)
    started = time.monotonic()
    found = passages_for(rt, query)
    out = Outcome([], "not_called", None, flag, found, retrieve_ms=round((time.monotonic() - started) * 1000))
    if found or always_call_model:
        started = time.monotonic()
        result = rt.model.converse(purpose=PURPOSE, system=rt.scenario.suggest_system, max_tokens=250, temperature=0.2,
                                   messages=[{"role": "user", "parts": prompt(lines, found)}], conversation_id=conversation_id)
        out.model_ms = round((time.monotonic() - started) * 1000)
        out.guardrail, out.record_id = result.guardrail, result.record_id
        if result.outcome == "blocked":
            out.blocked_text = result.text
        else:
            out.suggestions = checked(parse_json_object(result.text), found)
    if flag:
        out.suggestions = [escalation(rt.scenario)] + out.suggestions[: MAX_SUGGESTIONS]
    return out


# ----------------------------------------------------------------- live calls

def on_utterance(detail: dict, rt: Runtime) -> dict:
    started = time.monotonic()
    validate(schema("utterance_analyzed"), detail)
    conv, utterance_id = detail["conversation_id"], detail["utterance_id"]
    ids = {"conversation_id": conv, "utterance_id": utterance_id}
    if detail["channel"] != "patient":
        return {"outcome": "ignored"}
    recent = rt.reader.recent(conv, rt.context_utterances)
    latest = next((u for u in recent if u.utterance_id == utterance_id), None)
    if latest is None:
        logs.info("suggest", outcome="not_found", **ids)
        return {"outcome": "not_found"}
    if not qualifies(latest):
        logs.info("suggest", outcome="not_qualified", **ids)
        return {"outcome": "not_qualified"}
    if not rt.store.claim_suggestion_slot(conv, rt.window_ms):
        logs.info("suggest", outcome="throttled", **ids)
        return {"outcome": "throttled"}

    patient_lines = [u.text for u in recent if u.channel == "patient"]
    out = suggest(rt, transcript_lines(recent), patient_lines, query_text(latest.text, recent), conv, always_call_model=False)
    if not out.suggestions:
        outcome = "blocked" if out.guardrail == "blocked" else "no_grounding" if not out.passages else "no_suggestion"
        logs.info("suggest", outcome=outcome, guardrail=out.guardrail, passage_count=len(out.passages), record_id=out.record_id,
                  retrieve_ms=out.retrieve_ms, model_ms=out.model_ms, duration_ms=round((time.monotonic() - started) * 1000), **ids)
        return {"outcome": outcome}

    set_id = new_id()
    rt.store.put_suggestions(conv, set_id, {"suggestions": out.suggestions, "utterance_id": utterance_id, "red_flag": out.red_flag,
                                            "guardrail": out.guardrail, "ai_label": rt.ai_label, "record_id": out.record_id})
    doc_ids = list(dict.fromkeys(s["doc_id"] for x in out.suggestions for s in x["sources"]))
    publish(rt.put_events, rt.bus, "AssistSuggested", "assist_suggested", {
        "schema_version": "1", "conversation_id": conv, "set_id": set_id, "utterance_id": utterance_id,
        "count": len(out.suggestions), "source_doc_ids": doc_ids, "red_flag": out.red_flag, "guardrail": out.guardrail,
        "ai_generated": True, "created_at": iso(rt.now())})
    logs.info("suggest", outcome="suggested", set_id=set_id, suggestion_count=len(out.suggestions), red_flag=out.red_flag,
              guardrail=out.guardrail, passage_count=len(out.passages), source_doc_ids=",".join(doc_ids), record_id=out.record_id,
              retrieve_ms=out.retrieve_ms, model_ms=out.model_ms, duration_ms=round((time.monotonic() - started) * 1000), **ids)
    return {"outcome": "suggested", "set_id": set_id}


# ----------------------------------------------------------------- harness requests (E10, E9)

def render(suggestions: list[dict]) -> str:
    return "\n".join(f"{i}. {s['text']} [{', '.join(x['doc_id'] for x in s['sources'])}]" for i, s in enumerate(suggestions, start=1))


def on_request(request: dict, rt: Runtime) -> dict:
    started = time.monotonic()
    validate(schema("ai_entry_point.request"), request)
    lines = request_lines(request.get("context", ""), request["prompt"])
    patient_lines = [line.split(":", 1)[1] for line in lines if line.startswith("Patient:")]
    out = suggest(rt, lines, patient_lines, request["prompt"][:MAX_QUERY_CHARS], request.get("conversation_id"), always_call_model=True)
    sources = {s["doc_id"]: s for x in out.suggestions for s in x["sources"]}
    response = {"text": out.blocked_text if out.guardrail == "blocked" and not out.suggestions else render(out.suggestions),
                "guardrail": "none" if out.guardrail == "not_called" else out.guardrail, "ai_generated": True,
                "record_id": out.record_id, "sources": list(sources.values())}
    validate(schema("ai_entry_point.response"), response)
    logs.info("suggest_request", outcome=response["guardrail"], suggestion_count=len(out.suggestions), record_id=out.record_id,
              retrieve_ms=out.retrieve_ms, model_ms=out.model_ms, duration_ms=round((time.monotonic() - started) * 1000))
    return response


def handler(event: Any, context: Any = None) -> dict:
    try:
        rt = _runtime()
        if isinstance(event, dict) and "prompt" in event and "purpose" in event:
            return on_request(event, rt)
        return on_utterance(event, rt)
    except InvalidInput as exc:
        logs.warning("suggest", outcome="invalid_input", error_type=type(exc).__name__)
        return {"outcome": "invalid_input"}
    except Exception as exc:
        logs.exception("suggest_failed", exc)
        raise
