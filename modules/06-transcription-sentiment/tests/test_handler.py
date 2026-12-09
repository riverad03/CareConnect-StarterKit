"""Analyzer: final utterances in, insights out, once; CareConnect calls only; no text off the table (requirements 1-3)."""

from __future__ import annotations

import json
import threading

from conftest import CONV, NURSE_LINE, OTHER_CONV, PATIENT_LINE, PATIENT_NAME_LINE, TABLE, status_event, utterance_event
from transcripts import handler
from transcripts.store import TranscriptStore, call_sentiment


def details(events, detail_type):
    return [json.loads(e["Detail"]) for e in events.entries if e["DetailType"] == detail_type]


def test_patient_utterance_gets_sentiment_and_entities(rt, events, dynamodb):
    assert handler.process(utterance_event(), rt) == {"outcome": "analyzed"}
    (detail,) = details(events, "UtteranceAnalyzed")
    assert detail["channel"] == "patient"
    assert detail["sentiment"] == {"label": "NEGATIVE", "score": 0.85}
    assert detail["entity_counts"] == {"MEDICATION": 1, "MEDICAL_CONDITION": 1}
    assert detail["call_sentiment"]["label"] == "NEGATIVE"
    item = dynamodb.get_item(TableName=TABLE, Key={"pk": {"S": f"CALL#{CONV}"}, "sk": {"S": "UTT#0000004200#utt-0001"}})["Item"]
    assert item["text"]["S"] == PATIENT_LINE
    stored = json.loads(item["entities"]["S"])
    assert {e["category"] for e in stored} == {"MEDICATION", "MEDICAL_CONDITION"}
    assert stored[1]["traits"] == ["SYMPTOM"]


def test_events_never_carry_text(rt, events):
    handler.process(utterance_event(), rt)
    handler.process(status_event(), rt)
    blob = json.dumps(events.entries)
    for fragment in ("water pill", "swollen", PATIENT_LINE):
        assert fragment not in blob


def test_nurse_utterance_gets_entities_but_no_sentiment(rt, events, comprehend):
    handler.process(utterance_event(NURSE_LINE, channel="INTERNAL", utterance_id="utt-0002"), rt)
    (detail,) = details(events, "UtteranceAnalyzed")
    assert detail["channel"] == "nurse" and "sentiment" not in detail
    assert comprehend.calls == 0


def test_phi_and_low_confidence_entities_are_dropped(rt, dynamodb):
    handler.process(utterance_event(PATIENT_NAME_LINE, utterance_id="utt-0003"), rt)
    item = dynamodb.get_item(TableName=TABLE, Key={"pk": {"S": f"CALL#{CONV}"}, "sk": {"S": "UTT#0000004200#utt-0003"}})["Item"]
    assert json.loads(item["entities"]["S"]) == []


def test_duplicate_delivery_is_processed_once(rt, events, comprehend, medical):
    handler.process(utterance_event(), rt)
    assert handler.process(utterance_event(), rt) == {"outcome": "duplicate"}
    assert len(details(events, "UtteranceAnalyzed")) == 1
    assert comprehend.calls == 1 and medical.calls == 1   # no AWS AI calls for a duplicate


def test_partial_utterances_are_ignored(rt, events):
    assert handler.process(utterance_event(final=False), rt) == {"outcome": "ignored"}
    assert events.entries == []


def test_other_teams_calls_are_dropped_and_cached(rt, events, genesys, comprehend):
    assert handler.process(utterance_event(conversation=OTHER_CONV), rt) == {"outcome": "not_careconnect"}
    handler.process(utterance_event(conversation=OTHER_CONV, utterance_id="utt-0009"), rt)
    assert genesys.calls == 1 and comprehend.calls == 0 and events.entries == []


def test_marker_set_after_first_utterance_is_picked_up(rt, events, genesys, dynamodb):
    # Transcription can start on the IVR leg, before the flow marks the call.
    clock = [1_000_000.0]
    rt.store = TranscriptStore(TABLE, dynamodb, clock=lambda: clock[0])
    genesys.careconnect = set()
    assert handler.process(utterance_event(utterance_id="utt-0007"), rt) == {"outcome": "not_careconnect"}
    genesys.careconnect = {CONV}
    assert handler.process(utterance_event(utterance_id="utt-0008"), rt) == {"outcome": "not_careconnect"}  # "no" still fresh
    clock[0] += 6
    assert handler.process(utterance_event(), rt) == {"outcome": "analyzed"}
    assert genesys.calls == 2 and len(details(events, "UtteranceAnalyzed")) == 1


def test_call_ended_published_once_with_the_call_sentiment(rt, events):
    handler.process(status_event("SESSION_ONGOING"), rt)
    handler.process(utterance_event(), rt)
    handler.process(utterance_event(NURSE_LINE, channel="INTERNAL", utterance_id="utt-0002", offset=7000), rt)
    handler.process(status_event(), rt)
    assert handler.process(status_event(), rt) == {"outcome": "duplicate"}
    (ended,) = details(events, "CallEnded")
    assert ended["utterances"] == 2 and ended["call_sentiment"]["label"] == "NEGATIVE"


def test_sentiment_sums_survive_concurrent_updates(dynamodb):
    store = TranscriptStore(TABLE, dynamodb)
    sentiment = {"label": "NEUTRAL", "scores": {"positive": 0.1, "negative": 0.1, "neutral": 0.7, "mixed": 0.1}}
    threads = [threading.Thread(target=store.add_utterance_to_call, args=(CONV, sentiment)) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    totals = dynamodb.get_item(TableName=TABLE, Key={"pk": {"S": f"CALL#{CONV}"}, "sk": {"S": "META"}})["Item"]
    assert totals["utterances"]["N"] == "20"
    assert call_sentiment(totals) == {"label": "NEUTRAL", "score": 0.7, "scored_utterances": 20}


def test_long_text_is_truncated_for_comprehend(rt, dynamodb):
    long_text = "water pill " * 600   # about 6,600 bytes: over the sentiment limit
    handler.process(utterance_event(long_text, utterance_id="utt-0004"), rt)
    item = dynamodb.get_item(TableName=TABLE, Key={"pk": {"S": f"CALL#{CONV}"}, "sk": {"S": "UTT#0000004200#utt-0004"}})["Item"]
    assert item["truncated"]["BOOL"] is True


def test_invalid_event_is_dropped(rt, events):
    assert handler.process({"detail": {"eventBody": {"transcripts": []}}}, rt) == {"outcome": "invalid_event"}


def test_logs_hold_no_text(rt, capsys):
    handler.process(utterance_event(), rt)
    handler.process(utterance_event(PATIENT_NAME_LINE, utterance_id="utt-0003"), rt)
    handler.process(status_event(), rt)
    out = capsys.readouterr().out
    assert out
    for fragment in ("water pill", "swollen", "Robin", "Testerson", PATIENT_LINE):
        assert fragment not in out
