"""Push: the right update to subscribed agents only, read only when someone is listening (requirements 3.2-3.3, 5)."""

from __future__ import annotations

from conftest import CONV, SET_ID, put_suggestions, put_summary, put_utterance
from agent_app import push


def event(detail_type, **detail):
    return {"detail-type": detail_type, "detail": {"schema_version": "1", "conversation_id": CONV, **detail}}


def subscribed(connections, *ids):
    for connection_id in ids:
        connections.subscribe(connection_id, CONV, "user-0001")


def test_utterance_reaches_every_subscriber(dynamodb, push_rt, connections, ws):
    put_utterance(dynamodb)
    subscribed(connections, "conn-1", "conn-2")
    push.process(event("UtteranceAnalyzed", utterance_id="utt-0001", offset_ms=4200, channel="patient",
                       call_sentiment={"label": "NEGATIVE", "score": 0.7}), push_rt)
    for c in ("conn-1", "conn-2"):
        (m,) = ws.sent[c]
        assert m["type"] == "utterance" and m["utterance"]["text"].startswith("I ran out") and m["call_sentiment"]["label"] == "NEGATIVE"


def test_suggestions_summary_and_call_end(dynamodb, push_rt, connections, ws):
    put_suggestions(dynamodb)
    put_summary(dynamodb)
    subscribed(connections, "conn-1")
    push.process(event("AssistSuggested", set_id=SET_ID), push_rt)
    push.process(event("CallEnded", utterances=3), push_rt)
    push.process(event("CallSummarized", status="ready"), push_rt)
    assert [m["type"] for m in ws.sent["conn-1"]] == ["suggestions", "call_ended", "summary"]
    assert ws.sent["conn-1"][0]["set"]["set_id"] == SET_ID


def test_nothing_is_read_without_subscribers(push_rt, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("read without a subscriber")
    monkeypatch.setattr(push_rt.readers, "utterance", boom)
    assert push.process(event("UtteranceAnalyzed", utterance_id="utt-0001", offset_ms=4200, channel="patient"), push_rt) == \
        {"outcome": "no_subscribers"}


def test_gone_connections_are_forgotten(dynamodb, push_rt, connections, ws):
    put_suggestions(dynamodb)
    subscribed(connections, "conn-1", "conn-2")
    ws.gone.add("conn-2")
    push.process(event("AssistSuggested", set_id=SET_ID), push_rt)
    assert "conn-1" in ws.sent and connections.subscribers(CONV) == ["conn-1"]


def test_pending_summary_isnt_sent(dynamodb, push_rt, connections, ws):
    put_summary(dynamodb, status="pending")
    subscribed(connections, "conn-1")
    assert push.process(event("CallSummarized", status="ready"), push_rt) == {"outcome": "not_found"}
    assert ws.sent == {}


def test_push_logs_ids_only(dynamodb, push_rt, connections, capsys):
    put_suggestions(dynamodb)
    subscribed(connections, "conn-1")
    push.process(event("AssistSuggested", set_id=SET_ID), push_rt)
    out = capsys.readouterr().out
    assert SET_ID in out and "both legs" not in out
