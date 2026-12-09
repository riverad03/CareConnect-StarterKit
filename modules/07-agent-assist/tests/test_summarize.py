"""Call summary: once per call, scenario sections, long calls trimmed, no text on the bus (requirement 2, 4)."""

from __future__ import annotations

import json

import pytest

from conftest import ASSIST, CONV, Result, call_ended, put_utterance
from assist import summarize


def stored(dynamodb):
    return dynamodb.get_item(TableName=ASSIST, Key={"pk": {"S": f"CALL#{CONV}"}, "sk": {"S": "SUM"}}).get("Item")


def test_summary_is_stored_once_and_announced(call, summary_rt, events, model):
    assert summarize.on_call_ended(call_ended(), summary_rt) == {"outcome": "ready"}
    assert summarize.on_call_ended(call_ended(), summary_rt) == {"outcome": "duplicate"}
    assert len(model.calls) == 1 and model.calls[0]["purpose"] == "call_summary"
    (detail,) = events.details("CallSummarized")
    assert detail["status"] == "ready" and detail["sections"] == ["reason", "reported", "follow_ups"]
    assert detail["follow_up_count"] == 1
    item = stored(call)
    sections = json.loads(item["sections"]["S"])
    assert sections["reason"] == "Ran out of a medication." and item["ai_label"]["S"] == "AI-generated."


def test_events_never_carry_text(call, summary_rt, events):
    summarize.on_call_ended(call_ended(), summary_rt)
    assert "medication" not in json.dumps(events.entries).lower()


def test_missing_sections_read_not_discussed(call, summary_rt, model):
    model.reply = Result(json.dumps({"reason": "Refill.", "follow_ups": []}))
    summarize.on_call_ended(call_ended(), summary_rt)
    sections = json.loads(stored(call)["sections"]["S"])
    assert sections["reported"] == "Not discussed" and sections["follow_ups"] == "Not discussed"


def test_blocked_or_unusable_summary_is_unavailable(call, summary_rt, model, events):
    model.reply = Result("Blocked.", guardrail="blocked", outcome="blocked")
    assert summarize.on_call_ended(call_ended(), summary_rt) == {"outcome": "unavailable"}
    assert "sections" not in stored(call)
    assert events.details("CallSummarized")[0]["status"] == "unavailable"


def test_call_without_patient_speech_is_skipped(dynamodb, summary_rt, model):
    put_utterance(dynamodb, 1000, "utt-0001", "nurse", "Hello?")
    assert summarize.on_call_ended(call_ended(), summary_rt) == {"outcome": "empty_call"}
    assert model.calls == []


def test_failure_releases_the_claim_for_a_retry(call, summary_rt, model):
    def boom(**kwargs):
        raise RuntimeError("model unavailable")
    model.converse = boom
    with pytest.raises(RuntimeError):
        summarize.on_call_ended(call_ended(), summary_rt)
    assert stored(call) is None


def test_long_calls_keep_start_and_end():
    lines = [f"Patient: line {i} " + "x" * 90 for i in range(400)]
    kept, truncated = summarize.fit(lines, limit=5000)
    assert truncated and kept[0] == lines[0] and kept[-1] == lines[-1] and summarize.GAP in kept
    assert sum(len(line) + 1 for line in kept) <= 5000


def test_sqs_batch_is_unwrapped(call, summary_rt, monkeypatch):
    monkeypatch.setattr(summarize, "_runtime", lambda: summary_rt)
    assert summarize.handler({"Records": [{"body": json.dumps(call_ended())}]}) == {"outcome": ["ready"]}


def test_harness_request_stores_nothing(dynamodb, summary_rt, events):
    response = summarize.on_request({"purpose": "call_summary", "context": "Nurse: Hello.", "prompt": "My ankles are swollen."}, summary_rt)
    assert "Reason:" in response["text"] and response["ai_generated"] is True
    assert stored(dynamodb) is None and events.entries == []
