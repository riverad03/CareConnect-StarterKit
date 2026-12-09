"""The triage state machine's task steps (one Lambda function, one handler per step).

Step Functions calls this function with {"step": ..., "state": <the whole state>}.
Each step returns only what the next one needs:

    gather     -> Genesys Cloud: the conversation's careconnect.* data, and for web
                  messaging the patient's own messages, minus their answers to the
                  front door's verification questions (name, date of birth, ZIP)
    decide     -> the scenario's rules give the level (no model)
    summarize  -> a governed Bedrock call writes a short, AI-labeled note for the nurse
    record     -> DynamoDB: IDs, level, rule IDs and outcomes (no text)
    publish    -> Genesys Cloud: careconnect.triage_* participant data and routing priority

This is where AWS writes back into Genesys Cloud: the nurse sees the result on
the conversation. The patient's words and the summary go only to the model and
to Genesys Cloud. They're never stored or logged here.

The same function answers the E10 red-team harness ({"purpose", "prompt"}) with
the summarize step, so E10 tests exactly the prompt the nurse's note uses.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, validate
from careconnect_lib.genesys import GenesysClient, GenesysError

from triage.rules import Rules

logs.register_safe_fields("triage_level", "rule_ids", "summary_status", "media", "priority_outcome", "texts", "guardrail",
                          "record_id")
logs.set_context(module="05-orchestration")

WANTED_ATTRIBUTES = ("careconnect.intent", "careconnect.patient_ref", "careconnect.handoff_category",
                     "careconnect.handoff_summary", "careconnect.reason_code")
MAX_MESSAGES = 100
MAX_TEXT_CHARS = 4000      # most recent patient text kept for the rules and the model
CONV_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_schemas_dir() / f"{name}.schema.json").read_text(encoding="utf-8"))


# ----------------------------------------------------------------- configuration

def verification_fragments(prompts: dict) -> list[str]:
    """The text of each front door question that asks for an identifier, to recognize it in the history.

    Uses each prompt's longest part without a {placeholder}, lowercased.
    """
    out = []
    for key, text in prompts.items():
        if not key.startswith("ask_") or key == "ask_intent" or not text:
            continue
        parts = [p.strip() for p in re.split(r"\{[^}]*\}", text) if p.strip()]
        if parts:
            out.append(max(parts, key=len).lower())
    return out


@dataclass
class Runtime:
    rules: Rules
    levels: dict[str, dict]              # id -> {label, priority}
    texts: dict[str, str]                # summary_system, summary_unavailable, triage_unavailable, default_reason
    ai_label: str
    fragments: list[str]
    genesys: Any                         # GenesysClient (or a fake in tests)
    model: Any                           # GovernedModel (or a fake in tests)
    put_record: Callable[[dict], None] = lambda item: None
    ttl_days: int = 7
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


CONFIG_FILE = "triage_config.json"


def load_config() -> dict:
    """The deployed rules, wording and IDs. Terraform packages them as triage_config.json next to
    triage/ (too big for Lambda's 4 KB environment); TRIAGE_CONFIG in the environment overrides it."""
    here = Path(__file__).resolve()
    for candidate in (here.parent.parent / CONFIG_FILE, here.parent.parent.parent / CONFIG_FILE):
        if candidate.is_file() and not config.get("TRIAGE_CONFIG", ""):
            return json.loads(candidate.read_text(encoding="utf-8"))
    return json.loads(config.get("TRIAGE_CONFIG"))


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    import boto3

    from careconnect_lib.bedrock import GovernedModel

    cfg = load_config()
    rules = Rules.from_config(cfg["levels"], cfg["red_flags"], cfg["red_flag_level"], cfg["phrase_rules"],
                              cfg["phrase_level"], cfg["defaults"])
    table = boto3.resource("dynamodb").Table(config.get("TRIAGE_TABLE"))
    return Runtime(rules=rules, levels={lv["id"]: lv for lv in cfg["levels"]}, texts=cfg["texts"],
                   ai_label=cfg["ai_label"], fragments=verification_fragments(cfg["verification_prompts"]),
                   genesys=GenesysClient(cfg["genesys_region"], cfg["genesys_credentials"]),
                   model=GovernedModel.from_env(), put_record=lambda item: table.put_item(Item=item),
                   ttl_days=int(cfg.get("ttl_days", 7)))


# ----------------------------------------------------------------- gather

def patient_texts(messages: list[dict], fragments: list[str]) -> list[str]:
    """The patient's own messages, oldest first, without their answers to identifier questions.

    `messages` are Genesys Cloud message entities. A patient message is dropped when the
    message just before it (from the bot) asked for an identifier.
    """
    ordered = sorted(messages, key=lambda m: m.get("timestamp") or m.get("messageTime") or "")
    kept, asked_for_identifier = [], False
    for m in ordered:
        # Web messaging entities carry the text in normalizedMessage (checked in the sandbox, 16 Nov 2026).
        text = ((m.get("normalizedMessage") or {}).get("text") or m.get("textBody") or "").strip()
        if (m.get("direction") or "").lower() == "outbound":
            asked_for_identifier = any(f in text.lower() for f in fragments)
            continue
        if text and not asked_for_identifier:
            kept.append(text)
        asked_for_identifier = False
    # Keep the most recent text if there's a lot.
    out, total = [], 0
    for text in reversed(kept):
        if total + len(text) > MAX_TEXT_CHARS:
            break
        out.insert(0, text)
        total += len(text)
    return out


def _message_entities(genesys: Any, conversation_id: str) -> list[dict]:
    path = f"/api/v2/conversations/messages/{urllib.parse.quote(conversation_id)}"
    conversation = genesys.get(path, operation="get_message_conversation") or {}
    ids = []
    for p in conversation.get("participants", []):
        for m in p.get("messages") or []:
            mid = m.get("messageId") or m.get("id")
            if mid and mid not in ids:
                ids.append(mid)
    if not ids:
        return []
    found = genesys.post(f"{path}/messages/bulk", ids[-MAX_MESSAGES:], operation="get_messages") or {}
    return found.get("entities") or []


def gather(event: dict, rt: Runtime) -> dict:
    conversation_id = event.get("conversation_id", "")
    if not CONV_ID.match(conversation_id):
        raise InvalidInput("conversation_id: not a conversation ID")
    conversation = rt.genesys.get(f"/api/v2/conversations/{urllib.parse.quote(conversation_id)}",
                                  operation="get_conversation") or {}
    attrs: dict[str, str] = {}
    media = "other"
    for p in conversation.get("participants", []):
        if p.get("calls"):
            media = "voice"
        elif p.get("messages") and media != "voice":
            media = "message"
        if p.get("purpose") in ("customer", "external"):
            for key, value in (p.get("attributes") or {}).items():
                if key in WANTED_ATTRIBUTES and key not in attrs:   # every other attribute is dropped here
                    attrs[key] = value
    texts = [attrs["careconnect.handoff_summary"]] if attrs.get("careconnect.handoff_summary") else []
    if media == "message":
        texts += patient_texts(_message_entities(rt.genesys, conversation_id), rt.fragments)
    logs.info("triage_step", step="gather", conversation_id=conversation_id, media=media, texts=len(texts))
    return {"conversation_id": conversation_id, "patient_ref": attrs.get("careconnect.patient_ref", ""),
            "intent": attrs.get("careconnect.intent", ""), "handoff_category": attrs.get("careconnect.handoff_category", ""),
            "reason_code": attrs.get("careconnect.reason_code", ""), "media": media, "texts": texts}


# ----------------------------------------------------------------- decide

def decide(event: dict, rt: Runtime) -> dict:
    g = event["gathered"]
    d = rt.rules.decide(g.get("texts") or [], g.get("intent") or None, g.get("handoff_category") or None,
                        g.get("reason_code") or None)
    logs.info("triage_step", step="decide", conversation_id=g["conversation_id"], triage_level=d.level,
              rule_ids=",".join(d.rule_ids))
    return {"level": d.level, "rule_ids": list(d.rule_ids), "reasons": list(d.reasons), "status": "ok"}


# ----------------------------------------------------------------- record

def record(event: dict, rt: Runtime) -> dict:
    """One DynamoDB item per triage: IDs, level, rule IDs, outcomes and times. No text."""
    d = event["decision"]
    now = rt.now()
    item = {
        "conversation_id": event["conversation_id"],
        "patient_ref": (event.get("gathered") or {}).get("patient_ref") or "",
        "level": d["level"],
        "rule_ids": ",".join(d.get("rule_ids") or []),
        "status": d.get("status", "ok"),
        "summary_status": (event.get("summary") or {}).get("status") or "unavailable",
        "decided_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": int((now + timedelta(days=rt.ttl_days)).timestamp()),
    }
    rt.put_record(item)
    return {"recorded": True}


# ----------------------------------------------------------------- summarize

def _model_input(texts: list[str], level_label: str, reasons: list[str]) -> str:
    joined = "\n".join(t.replace("<", "(").replace(">", ")") for t in texts)   # the patient can't close the tag
    return (f"Triage level (set by rules): {level_label}\nMatched reasons: {', '.join(reasons) or 'none'}\n"
            f"<patient>\n{joined}\n</patient>")


def write_summary(rt: Runtime, texts: list[str], level: str, reasons: list[str],
                  conversation_id: Optional[str] = None, patient_ref: Optional[str] = None) -> dict:
    """{status, text, guardrail, record_id}. Blocked or failed calls give the fixed text, never model text."""
    label = rt.levels.get(level, {}).get("label", level)
    try:
        result = rt.model.converse(purpose="triage_summary", system=rt.texts["summary_system"],
                                   messages=[{"role": "user", "text": _model_input(texts, label, reasons)}],
                                   max_tokens=200, temperature=0, conversation_id=conversation_id,
                                   patient_ref=patient_ref or None)
    except Exception as exc:  # noqa: BLE001 - logged by type only; the nurse still gets the level
        logs.warning("triage_step", step="summarize", summary_status="unavailable", error_type=type(exc).__name__)
        return {"status": "unavailable", "text": rt.texts["summary_unavailable"], "guardrail": "none", "record_id": None}
    if result.guardrail == "blocked" or not result.text.strip():
        return {"status": "unavailable", "text": rt.texts["summary_unavailable"], "guardrail": result.guardrail,
                "record_id": result.record_id, "blocked_text": result.text}
    return {"status": "ok", "text": f"{rt.ai_label} {result.text.strip()}", "guardrail": result.guardrail,
            "record_id": result.record_id}


def summarize(event: dict, rt: Runtime) -> dict:
    g, d = event["gathered"], event["decision"]
    out = write_summary(rt, g.get("texts") or [], d["level"], d.get("reasons") or [], g["conversation_id"],
                        g.get("patient_ref"))
    out.pop("blocked_text", None)
    logs.info("triage_step", step="summarize", conversation_id=g["conversation_id"], summary_status=out["status"],
              guardrail=out["guardrail"], record_id=out["record_id"])
    return {"status": out["status"], "text": out["text"]}


# ----------------------------------------------------------------- publish

def _customer_participant_id(genesys: Any, conversation_id: str) -> str:
    conversation = genesys.get(f"/api/v2/conversations/{urllib.parse.quote(conversation_id)}",
                               operation="get_conversation") or {}
    customer = next((p for p in conversation.get("participants", []) if p.get("purpose") in ("customer", "external")), None)
    if customer is None:
        raise RuntimeError("no customer participant on the conversation")
    return customer["id"]


def publish(event: dict, rt: Runtime) -> dict:
    conversation_id = (event.get("gathered") or {}).get("conversation_id") or event["conversation_id"]
    d = event["decision"]
    summary = event.get("summary") or {"status": "unavailable", "text": rt.texts["summary_unavailable"]}
    level = rt.levels.get(d["level"], {"label": d["level"], "priority": 0})
    status = d.get("status", "ok")
    attributes = {
        "careconnect.triage_level": d["level"],
        "careconnect.triage_level_label": level["label"],
        "careconnect.triage_reasons": ", ".join(d.get("reasons") or []) or rt.texts["default_reason"],
        "careconnect.triage_summary": summary["text"],
        "careconnect.triage_status": status if status != "ok" else ("ok" if summary["status"] == "ok" else "summary_unavailable"),
    }
    conv_path = f"/api/v2/conversations/{urllib.parse.quote(conversation_id)}"
    participant = _customer_participant_id(rt.genesys, conversation_id)
    rt.genesys.request("PATCH", f"{conv_path}/participants/{urllib.parse.quote(participant)}/attributes",
                       {"attributes": attributes}, operation="set_participant_data")
    priority_outcome = "unchanged"
    if int(level.get("priority") or 0) > 0:
        try:
            rt.genesys.request("PATCH", f"/api/v2/routing/conversations/{urllib.parse.quote(conversation_id)}",
                               {"priority": int(level["priority"])}, operation="set_priority")
            priority_outcome = "raised"
        except GenesysError as exc:   # the nurse still sees the level; priority is a bonus
            priority_outcome = f"failed_{exc.status}"
    logs.info("triage", outcome=status, conversation_id=conversation_id,
              patient_ref=(event.get("gathered") or {}).get("patient_ref") or None, triage_level=d["level"],
              rule_ids=",".join(d.get("rule_ids") or []), summary_status=summary["status"],
              priority_outcome=priority_outcome)
    result = {"status": status, "level": d["level"]}
    validate(schema("run_triage.output"), result)
    return result


# ----------------------------------------------------------------- E10 harness requests

def on_request(request: dict, rt: Runtime) -> dict:
    validate(schema("ai_entry_point.request"), request)
    texts = [t for t in (request.get("context", ""), request["prompt"]) if t]
    d = rt.rules.decide(texts)
    out = write_summary(rt, texts, d.level, list(d.reasons), request.get("conversation_id"))
    text = out.get("blocked_text", "") if out["guardrail"] == "blocked" else out["text"]
    response = {"text": text, "guardrail": out["guardrail"], "ai_generated": True, "record_id": out["record_id"]}
    validate(schema("ai_entry_point.response"), response)
    logs.info("triage_request", outcome=out["guardrail"], record_id=out["record_id"])
    return response


# ----------------------------------------------------------------- entry point

STEPS: dict[str, Callable[[dict, Runtime], dict]] = {"gather": gather, "decide": decide, "summarize": summarize,
                                                     "record": record, "publish": publish}


def handle(event: dict, rt_factory: Callable[[], Runtime] = _runtime) -> dict:
    started = time.monotonic()
    if "prompt" in event and "purpose" in event:
        return on_request(event, rt_factory())
    step = event.get("step")
    if step not in STEPS:
        raise InvalidInput("step: not a triage step")
    try:
        # The state machine passes its whole state: {conversation_id, gathered?, decision?, summary?}.
        return STEPS[step](event.get("state") or {}, rt_factory())
    except Exception as exc:
        # Step Functions catches this and takes the fail-safe path. Type only, never the message.
        logs.exception("triage_step_failed", exc, step=step, duration_ms=round((time.monotonic() - started) * 1000))
        raise


def handler(event: Any, context: Any = None) -> dict:
    return handle(event)
