"""Shared fixtures for module 05 tests. Self-contained: synthetic rules, a fake Genesys Cloud and a fake model. No network."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import pytest

from triage import steps
from triage.rules import Rules

CONV = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
REF = "pr_" + "A" * 32
LEVELS = [{"id": "top", "label": "Top", "priority": 50}, {"id": "mid", "label": "Mid", "priority": 20},
          {"id": "low", "label": "Low", "priority": 0}]
RED_FLAGS = ["sky is falling", "can't stand"]
URGENT = [{"id": "wobble", "label": "a wobble", "phrases": ["wobbly", "keeps wobbling"]}]
DEFAULTS = {"intents": {"report_it": "low"}, "handoff_categories": {"alarm": "top"}, "otherwise": "low"}
TEXTS = {"summary_system": "SYSTEM", "summary_unavailable": "NO SUMMARY", "triage_unavailable": "NO TRIAGE",
         "default_reason": "DEFAULT"}
PROMPTS = {"ask_family_name": "What is your surname?", "ask_birth_date": "And your birthday, {first_name}?",
           "ask_intent": "What do you need?", "verified": "Thanks, {first_name}."}


def rules() -> Rules:
    return Rules.from_config(LEVELS, RED_FLAGS, "top", URGENT, "mid", DEFAULTS)


class FakeGenesys:
    """Answers the few Platform API calls triage makes, and records writes."""

    def __init__(self, attributes=None, media="message", messages=None, fail_priority=False):
        self.attributes = attributes or {}
        self.media = media
        self.messages = messages or []
        self.fail_priority = fail_priority
        self.writes: list[tuple[str, str, dict]] = []

    def get(self, path, operation="get"):
        if path.startswith("/api/v2/conversations/messages/"):
            return {"participants": [{"messages": [{"messageId": m["id"]} for m in self.messages]}]}
        channel = {"messages": [{}]} if self.media == "message" else {"calls": [{}]}
        return {"participants": [
            {"id": "cust-1", "purpose": "customer", "attributes": {**self.attributes, "other.secret": "x"}, **channel},
            {"id": "acd-1", "purpose": "acd", **channel},
        ]}

    def post(self, path, body, operation="post"):
        return {"entities": [m for m in self.messages if m["id"] in body]}

    def request(self, method, path, body=None, operation="request"):
        if operation == "set_priority" and self.fail_priority:
            from careconnect_lib.genesys import GenesysError

            raise GenesysError(403, operation)
        self.writes.append((method, path, body))
        return None


@dataclass
class FakeResult:
    text: str
    guardrail: str = "none"
    outcome: str = "ok"
    record_id: str = "f" * 32


class FakeModel:
    def __init__(self, reply="Patient reports a wobble.", guardrail="none", fail=False):
        self.reply, self.guardrail, self.fail = reply, guardrail, fail
        self.calls: list[dict] = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise TimeoutError("synthetic")
        return FakeResult(self.reply, self.guardrail, "blocked" if self.guardrail == "blocked" else "ok")


def runtime(genesys=None, model=None, records=None) -> steps.Runtime:
    store = records if records is not None else []
    return steps.Runtime(rules=rules(), levels={lv["id"]: lv for lv in LEVELS}, texts=TEXTS, ai_label="[AI]",
                         fragments=steps.verification_fragments(PROMPTS), genesys=genesys or FakeGenesys(),
                         model=model or FakeModel(), put_record=store.append, ttl_days=7,
                         now=lambda: datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc))


def msg(i, direction, text):
    """A Genesys Cloud web messaging entity, in the shape the bulk messages API returns."""
    return {"id": f"m{i}", "direction": direction, "normalizedMessage": {"type": "Text", "text": text},
            "timestamp": f"2026-11-15T12:00:{i:02d}.000Z"}


@pytest.fixture
def records():
    return []
