"""WebSocket access and backlog: only an agent on the call gets anything; tokens are never kept (requirements 2, 3.1, 5)."""

from __future__ import annotations

import json

from conftest import BAD_TOKEN, CONNECTIONS, CONV, OTHER_CONV, TOKEN, USER, put_suggestions, put_summary, put_utterance, subscribe_body, ws_event
from agent_app import common, socket_api


def stored_items(dynamodb):
    return dynamodb.scan(TableName=CONNECTIONS)["Items"]


def test_agent_on_the_call_gets_the_backlog(dynamodb, socket_rt, ws):
    put_utterance(dynamodb)
    put_suggestions(dynamodb)
    put_summary(dynamodb)
    socket_api.handle(ws_event("$connect"), socket_rt)
    socket_api.handle(ws_event("subscribe", body=subscribe_body()), socket_rt)
    (backlog,) = ws.sent["conn-1"]
    assert backlog["type"] == "backlog" and backlog["parts"] == 1
    (u,) = backlog["utterances"]
    assert u["entities"] == [{"category": "MEDICATION", "text": "test pill"}]       # PHI entities never reach the screen
    assert u["sentiment"] == {"label": "NEGATIVE", "score": 0.81}
    assert backlog["suggestion_sets"][0]["suggestions"][0]["sources"][0]["doc_id"] == "swelling"
    assert backlog["summary"]["sections"]["follow_ups"] == ["Refill today."]


def test_token_is_never_stored(dynamodb, socket_rt):
    socket_api.handle(ws_event("$connect"), socket_rt)
    socket_api.handle(ws_event("subscribe", body=subscribe_body()), socket_rt)
    blob = json.dumps(stored_items(dynamodb))
    assert TOKEN not in blob and USER in blob


def test_unknown_token_is_refused_and_closed(dynamodb, socket_rt, ws):
    socket_api.handle(ws_event("subscribe", body=subscribe_body(token=BAD_TOKEN)), socket_rt)
    assert ws.sent["conn-1"] == [{"type": "error", "code": "unauthorized"}] and ws.closed == ["conn-1"]
    assert not any(i["pk"]["S"].startswith("SUB#") for i in stored_items(dynamodb))


def test_conversation_the_user_isnt_on_is_forbidden(dynamodb, socket_rt, ws):
    put_utterance(dynamodb)
    socket_api.handle(ws_event("subscribe", body=subscribe_body(conversation=OTHER_CONV)), socket_rt)
    assert ws.sent["conn-1"] == [{"type": "error", "code": "forbidden"}] and ws.closed == ["conn-1"]


def test_malformed_requests_are_refused(socket_rt, ws, genesys):
    socket_api.handle(ws_event("subscribe", body="not json"), socket_rt)
    socket_api.handle(ws_event("subscribe", "conn-2", body={"action": "subscribe", "conversation_id": "x", "token": TOKEN}), socket_rt)
    assert ws.sent["conn-1"][0]["code"] == "invalid_request" and ws.sent["conn-2"][0]["code"] == "invalid_request"
    assert genesys.tokens_seen == []


def test_unknown_action_gets_an_error_but_stays_open(socket_rt, ws):
    socket_api.handle(ws_event("$default", body={"action": "dance"}), socket_rt)
    assert ws.sent["conn-1"] == [{"type": "error", "code": "unknown_action"}] and ws.closed == []


def test_disconnect_removes_the_subscription(dynamodb, socket_rt, connections):
    socket_api.handle(ws_event("$connect"), socket_rt)
    socket_api.handle(ws_event("subscribe", body=subscribe_body()), socket_rt)
    assert connections.subscribers(CONV) == ["conn-1"]
    socket_api.handle(ws_event("$disconnect"), socket_rt)
    assert connections.subscribers(CONV) == [] and stored_items(dynamodb) == []


def test_long_calls_are_split_under_the_size_limit(dynamodb, socket_rt, ws, monkeypatch):
    monkeypatch.setattr(common, "MAX_MESSAGE_BYTES", 2000)
    for i in range(30):
        put_utterance(dynamodb, offset=1000 + i, utterance_id=f"utt-{i:04d}", text="x" * 150)
    socket_api.handle(ws_event("subscribe", body=subscribe_body()), socket_rt)
    parts = ws.sent["conn-1"]
    assert len(parts) > 1 and {p["parts"] for p in parts} == {len(parts)}
    assert sum(len(p["utterances"]) for p in parts) == 30
    assert all(len(json.dumps(p)) < 2500 for p in parts)


def test_logs_hold_no_text_or_token(dynamodb, socket_rt, capsys):
    put_utterance(dynamodb)
    socket_api.handle(ws_event("subscribe", body=subscribe_body()), socket_rt)
    out = capsys.readouterr().out
    assert TOKEN not in out and "ankles" not in out and '"outcome":"subscribed"' in out
