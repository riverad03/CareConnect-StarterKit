"""Shared fixtures for module 09 tests.

Self-contained: moto DynamoDB tables shaped like module 06's transcripts and
module 07's assist table, module 09's connections table, a fake WebSocket
sender and a fake Genesys Cloud check. The tests pass in a copy of this folder
outside the repo (copy-out, eval E2).
"""

from __future__ import annotations

import json

import boto3
import pytest
from moto import mock_aws

from agent_app import push, socket_api
from agent_app.common import Connections, Gone, Readers
from agent_app.genesys_user import NotAllowed

TRANSCRIPTS = "careconnect-test-06-transcripts"
ASSIST = "careconnect-test-07-assist"
CONNECTIONS = "careconnect-test-09-connections"
CONV = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
OTHER_CONV = "9f9f9f9f-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
SET_ID = "5d2c1b0a9f8e4d7c6b5a4f3e2d1c0b9a"
# Fake tokens for tests, built from parts so they never look like a real credential.
TOKEN = "-".join(["synthetic", "test", "access", "0001"])
BAD_TOKEN = "-".join(["not", "a", "valid", "access", "value"])
USER = "user-0001"
PATIENT_LINE = "I ran out of my test pill and my ankles are swollen."   # synthetic


def _table(client, name):
    client.create_table(TableName=name, BillingMode="PAY_PER_REQUEST",
                        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}])


def put_utterance(client, offset=4200, utterance_id="utt-0001", channel="patient", text=PATIENT_LINE):
    item = {"pk": {"S": f"CALL#{CONV}"}, "sk": {"S": f"UTT#{offset:010d}#{utterance_id}"}, "channel": {"S": channel},
            "text": {"S": text}, "entities": {"S": json.dumps([
                {"category": "MEDICATION", "type": "GENERIC_NAME", "text": "test pill", "score": 0.8, "traits": []},
                {"category": "PROTECTED_HEALTH_INFORMATION", "type": "NAME", "text": "never shown", "score": 0.9}])}}
    if channel == "patient":
        item["sentiment"] = {"S": json.dumps({"label": "NEGATIVE", "scores": {"negative": 0.81, "positive": 0.05}})}
    client.put_item(TableName=TRANSCRIPTS, Item=item)


def put_suggestions(client):
    client.put_item(TableName=ASSIST, Item={
        "pk": {"S": f"CALL#{CONV}"}, "sk": {"S": f"SUG#1793372403000#{SET_ID}"}, "red_flag": {"BOOL": False},
        "ai_label": {"S": "AI-generated."}, "utterance_id": {"S": "utt-0001"}, "guardrail": {"S": "none"},
        "suggestions": {"S": json.dumps([{"text": "Ask about both legs.", "origin": "model",
                                          "sources": [{"doc_id": "swelling", "title": "Swelling", "passage": "One leg or both?"}]}])}})


def put_summary(client, status="ready"):
    item = {"pk": {"S": f"CALL#{CONV}"}, "sk": {"S": "SUM"}, "status": {"S": status}, "ai_label": {"S": "AI-generated draft."}}
    if status == "ready":
        item["sections"] = {"S": json.dumps({"reason": "Ran out of a medication.", "follow_ups": ["Refill today."]})}
    client.put_item(TableName=ASSIST, Item=item)


class FakeSocket:
    def __init__(self):
        self.sent: dict[str, list[dict]] = {}
        self.gone: set[str] = set()
        self.closed: list[str] = []

    def send(self, connection_id, data):
        if connection_id in self.gone:
            raise Gone()
        self.sent.setdefault(connection_id, []).append(json.loads(data))

    def close(self, connection_id):
        self.closed.append(connection_id)


class FakeGenesys:
    """Valid TOKEN belongs to USER, who is an agent on CONV only."""

    def __init__(self):
        self.tokens_seen: list[str] = []

    def __call__(self, token, conversation_id):
        self.tokens_seen.append(token)
        if token != TOKEN:
            raise NotAllowed("unauthorized")
        if conversation_id != CONV:
            raise NotAllowed("forbidden")
        return USER


@pytest.fixture
def dynamodb(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        for name in (TRANSCRIPTS, ASSIST, CONNECTIONS):
            _table(client, name)
        yield client


@pytest.fixture
def ws():
    return FakeSocket()


@pytest.fixture
def genesys():
    return FakeGenesys()


@pytest.fixture
def connections(dynamodb):
    return Connections(CONNECTIONS, dynamodb)


@pytest.fixture
def readers(dynamodb):
    return Readers(TRANSCRIPTS, ASSIST, dynamodb)


@pytest.fixture
def socket_rt(connections, readers, ws, genesys):
    return socket_api.Runtime(connections=connections, readers=readers, send=ws.send, close=ws.close, check=genesys)


@pytest.fixture
def push_rt(connections, readers, ws):
    return push.Runtime(connections=connections, readers=readers, send=ws.send)


def ws_event(route, connection_id="conn-1", body=None):
    event = {"requestContext": {"routeKey": route, "connectionId": connection_id}}
    if body is not None:
        event["body"] = json.dumps(body) if isinstance(body, dict) else body
    return event


def subscribe_body(conversation=CONV, token=TOKEN):
    return {"action": "subscribe", "conversation_id": conversation, "token": token}
