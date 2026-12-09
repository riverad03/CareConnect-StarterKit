"""Curated rows: the right facts, minimum fields only, valid against the contract."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from careconnect_lib.contracts import validate
from conftest import SENSITIVE
from ingest.mapping import curate, object_key

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "curated_conversation.schema.json").read_text())
NOW = "2026-11-17T16:00:00Z"


def rows(conversations):
    return [curate(c, NOW) for c in conversations]


def test_contained_self_service(conversations):
    row = rows(conversations)[0]
    assert row["contained"] is True and row["reached_queue"] is False and row["reached_agent"] is False
    assert row["intent"] == "prescription_refill" and row["verified"] is True and row["journey_step"] == "2"
    assert row["channel"] == "message" and row["bot_interactions"] == 6
    assert row["flow_seconds"] == 180.4
    assert [f["exit_reason"] for f in row["flows"]] == ["DISCONNECT", "DISCONNECT"]


def test_red_flag_handoff(conversations):
    row = rows(conversations)[1]
    assert row["contained"] is False and row["reached_queue"] is True
    assert row["handoff_category"] == "red_flag" and row["handoff_route"] == "nurse_line"
    assert row["queue_seconds"] == 41.0
    assert row["flows"] == [{"name": "Example Bot Flow (demo)", "type": "digitalbot", "exit_reason": "TRANSFER",
                             "transfer_type": "ACD"}]


def test_open_voice_call_with_an_agent(conversations):
    row = rows(conversations)[2]
    assert row["conversation_end"] is None and row["channel"] == "voice"
    assert row["reached_agent"] is True and row["contained"] is False
    assert row["verified"] is False and row["reason_code"] == "intent_needs_person"


def test_every_row_matches_the_contract(conversations):
    for row in rows(conversations):
        validate(SCHEMA, row)


def test_nothing_sensitive_reaches_a_row(conversations):
    text = json.dumps(rows(conversations))
    for value in SENSITIVE:
        assert value not in text
    for field in ("handoff_summary", "patient_ref", "participantName", "ani", "transferTargetName"):
        assert field not in text


def test_only_schema_fields(conversations):
    allowed = set(SCHEMA["properties"])
    for row in rows(conversations):
        assert set(row) <= allowed


@pytest.mark.parametrize("value, expected", [
    ("Prescription_Refill", "prescription_refill"),
    ("refill my meds please", None),        # free text is dropped, not stored
    ("x" * 80, None),
    (42, None),
])
def test_attribute_values_must_be_identifiers(conversations, value, expected):
    conversations[0]["participants"][0]["attributes"]["careconnect.intent"] = value
    assert curate(conversations[0], NOW)["intent"] == expected


def test_unusable_conversations_are_skipped():
    assert curate({"conversationId": "not-a-uuid", "conversationStart": "2026-11-17T14:00:00.000Z"}, NOW) is None
    assert curate({"conversationId": "00000000-0000-4000-8000-0000000000a9"}, NOW) is None


def test_one_key_per_conversation_by_start_day(conversations):
    row = rows(conversations)[0]
    assert object_key(row) == "curated/dt=2026-11-17/00000000-0000-4000-8000-0000000000a1.json"
    assert object_key(curate(conversations[0], "2026-11-18T01:00:00Z")) == object_key(row)   # reruns overwrite
