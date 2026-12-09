"""Demo inbox: only signed webhooks from this org are stored; the page needs its key."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets

import pytest

from conftest import CONVERSATION, TABLE
from reminders import inbox

TOKEN = secrets.token_hex(16)      # random per test run, never a real value
PAGE_KEY = secrets.token_hex(16)
ORG = "80000000-0000-4000-8000-000000000000"
BODY = {"id": "EXAMPLE-message-id", "type": "Text", "direction": "Outbound", "text": "Hi Robin",
        "conversationId": CONVERSATION, "channel": {"to": {"id": "careconnect-test-inbox"}}}


@pytest.fixture
def rt(dynamodb):
    return inbox.Runtime(table=TABLE, dynamodb=dynamodb, org_id=ORG, inbox_address="careconnect-test-inbox",
                         signature_token=lambda: TOKEN, page_key=lambda: PAGE_KEY, now=lambda: 1_790_000_000.0)


def webhook(body=BODY, signing_key=None, org=ORG, b64=False):
    raw = json.dumps(body).encode()
    key = (signing_key or TOKEN).encode()
    sig = "sha256=" + base64.b64encode(hmac.new(key, raw, hashlib.sha256).digest()).decode()
    return {"routeKey": "POST /webhook", "headers": {"X-Hub-Signature-256": sig, "Genesys-Organization-Id": org},
            "body": base64.b64encode(raw).decode() if b64 else raw.decode(), "isBase64Encoded": b64}


def messages(rt, key=PAGE_KEY):
    return inbox.process({"routeKey": "GET /inbox/messages", "headers": {"x-careconnect-key": key}}, rt)


def test_signed_message_is_stored_and_shown(rt):
    assert inbox.process(webhook(), rt)["statusCode"] == 200
    # A second message in the same conversation and second must not overwrite the first.
    assert inbox.process(webhook({**BODY, "id": "EXAMPLE-message-id-2"}, b64=True), rt)["statusCode"] == 200
    shown = json.loads(messages(rt)["body"])["messages"]
    assert [m["text"] for m in shown] == ["Hi Robin", "Hi Robin"]


def test_signature_is_base64_not_hex(rt):
    raw = json.dumps(BODY).encode()
    hex_sig = "sha256=" + hmac.new(TOKEN.encode(), raw, hashlib.sha256).hexdigest()
    event = {**webhook(), "headers": {"X-Hub-Signature-256": hex_sig, "Genesys-Organization-Id": ORG}}
    assert inbox.process(event, rt)["statusCode"] == 401


@pytest.mark.parametrize("event", [
    webhook(signing_key=secrets.token_hex(16)),
    webhook(org="90000000-0000-4000-8000-000000000000"),
    {**webhook(), "headers": {"Genesys-Organization-Id": ORG}},
])
def test_unsigned_or_foreign_requests_are_refused(rt, event, dynamodb):
    response = inbox.process(event, rt)
    assert response["statusCode"] == 401
    assert json.loads(response["body"]) == {"error": "unauthorized"}
    assert dynamodb.scan(TableName=TABLE)["Items"] == []


def test_a_redelivered_webhook_is_stored_once(rt):
    # Genesys Cloud re-sends a webhook it didn't see acknowledged in time.
    assert inbox.process(webhook(), rt)["statusCode"] == 200
    assert inbox.process(webhook(), rt)["statusCode"] == 200
    assert len(json.loads(messages(rt)["body"])["messages"]) == 1


def test_other_events_are_acknowledged_but_not_stored(rt, dynamodb):
    receipt = {"id": "x", "type": "Receipt", "direction": "Outbound", "conversationId": CONVERSATION}
    assert inbox.process(webhook(receipt), rt)["statusCode"] == 200
    assert dynamodb.scan(TableName=TABLE)["Items"] == []


def test_messages_need_the_page_key(rt):
    inbox.process(webhook(), rt)
    assert messages(rt, key="nope")["statusCode"] == 401
    assert messages(rt, key="")["statusCode"] == 401


def test_page_contains_no_data(rt):
    inbox.process(webhook(), rt)
    page = inbox.process({"routeKey": "GET /inbox", "headers": {}}, rt)
    assert page["headers"]["Content-Type"].startswith("text/html")
    assert "Hi Robin" not in page["body"]


def test_stored_messages_expire(rt, dynamodb):
    inbox.process(webhook(), rt)
    item = dynamodb.scan(TableName=TABLE)["Items"][0]
    assert int(item["expires_at"]["N"]) == 1_790_000_000 + 86400
    rt.now = lambda: 1_790_000_000.0 + 86401
    assert json.loads(messages(rt)["body"])["messages"] == []


def test_logs_hold_no_text(rt, capsys):
    inbox.process(webhook(), rt)
    messages(rt)
    assert "Hi Robin" not in capsys.readouterr().out
