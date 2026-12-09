"""Shared fixtures for module 07 tests.

Self-contained: a synthetic scenario (no scenario pack), moto DynamoDB tables
for module 06's transcripts and module 07's assist table, and fakes for
knowledge base retrieval, the governed model and EventBridge. The tests pass in
a copy of this folder outside the repo (copy-out, eval E2).
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from assist import suggest, summarize
from assist.common import AssistStore, Scenario, TranscriptReader

TRANSCRIPTS = "careconnect-test-06-transcripts"
ASSIST = "careconnect-test-07-assist"
BUS = "careconnect-test-07-assist"
NOW = datetime(2026, 10, 30, 15, 0, tzinfo=timezone.utc)
CONV = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
LABEL = "AI-generated."

# Synthetic content for tests only.
SCENARIO = Scenario.from_dict({
    "suggest_system_prompt": "Suggest next actions from the passages. JSON only.",
    "summary_system_prompt": "Summarize the call. JSON only.",
    "summary_sections": [{"key": "reason", "label": "Reason"}, {"key": "reported", "label": "Reported"},
                         {"key": "follow_ups", "label": "Follow-up"}],
    "red_flags": ["chest pain", "can't breathe"],
    "red_flag_escalation": {"text": "Escalate now.", "doc_id": "escalate"},
    "kb_documents": [{"doc_id": "escalate", "title": "Escalation", "body": "Stay on the line and transfer."},
                     {"doc_id": "refills", "title": "Refills", "body": "Check refills remaining."}],
})
PATIENT_LINE = "I ran out of my test pill and my ankles are swollen."
PATIENT_ENTITIES = [{"category": "MEDICATION", "type": "GENERIC_NAME", "text": "test pill", "score": 0.8, "traits": []},
                    {"category": "MEDICAL_CONDITION", "type": "DX_NAME", "text": "ankles are swollen", "score": 0.7, "traits": ["SYMPTOM"]}]


def put_utterance(client, offset, utterance_id, channel, text, entities=(), conv=CONV):
    client.put_item(TableName=TRANSCRIPTS, Item={
        "pk": {"S": f"CALL#{conv}"}, "sk": {"S": f"UTT#{offset:010d}#{utterance_id}"}, "channel": {"S": channel},
        "text": {"S": text}, "entities": {"S": json.dumps(list(entities))}})


def analyzed(utterance_id="utt-0002", channel="patient", conv=CONV):
    return {"schema_version": "1", "conversation_id": conv, "utterance_id": utterance_id, "channel": channel,
            "offset_ms": 4200, "entity_counts": {"MEDICATION": 1}, "analyzed_at": "2026-10-30T15:00:00Z"}


def call_ended(conv=CONV):
    return {"schema_version": "1", "conversation_id": conv, "utterances": 3, "ended_at": "2026-10-30T15:05:00Z"}


@dataclass
class Result:
    text: str
    guardrail: str = "none"
    outcome: str = "ok"
    record_id: str = "a" * 32


class FakeModel:
    def __init__(self):
        self.reply = Result(json.dumps({"suggestions": [{"text": "Check refills remaining.", "sources": ["p1"]}]}))
        self.calls: list[dict] = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return self.reply


class FakeRetrieve:
    def __init__(self):
        self.results = [{"doc_id": "refills", "title": "Refills", "text": "Check refills remaining.", "score": 0.6}]
        self.queries: list[str] = []

    def __call__(self, query, n):
        self.queries.append(query)
        return copy.deepcopy(self.results[:n])


class FakeEvents:
    def __init__(self):
        self.entries: list[dict] = []

    def __call__(self, entries):
        self.entries.extend(copy.deepcopy(entries))
        return {"FailedEntryCount": 0}

    def details(self, detail_type):
        return [json.loads(e["Detail"]) for e in self.entries if e["DetailType"] == detail_type]


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _table(client, name):
    client.create_table(
        TableName=name, BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}])


@pytest.fixture
def dynamodb(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        _table(client, TRANSCRIPTS)
        _table(client, ASSIST)
        yield client


@pytest.fixture
def call(dynamodb):
    """A short synthetic call: nurse greeting, then the patient's line with entities."""
    put_utterance(dynamodb, 1000, "utt-0001", "nurse", "Nurse line, how can I help?")
    put_utterance(dynamodb, 4200, "utt-0002", "patient", PATIENT_LINE, PATIENT_ENTITIES)
    return dynamodb


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def model():
    return FakeModel()


@pytest.fixture
def retrieve():
    return FakeRetrieve()


@pytest.fixture
def events():
    return FakeEvents()


@pytest.fixture
def suggest_rt(dynamodb, model, retrieve, events, clock) -> suggest.Runtime:
    return suggest.Runtime(reader=TranscriptReader(TRANSCRIPTS, dynamodb), store=AssistStore(ASSIST, dynamodb, clock=clock),
                           retrieve=retrieve, model=model, put_events=events, bus=BUS, scenario=SCENARIO, ai_label=LABEL,
                           now=lambda: NOW)


@pytest.fixture
def summary_rt(dynamodb, model, events, clock) -> summarize.Runtime:
    model.reply = Result(json.dumps({"reason": "Ran out of a medication.", "reported": "Ankles are swollen.",
                                     "follow_ups": ["Nurse sends a refill request today."]}))
    return summarize.Runtime(reader=TranscriptReader(TRANSCRIPTS, dynamodb), store=AssistStore(ASSIST, dynamodb, clock=clock),
                             model=model, put_events=events, bus=BUS, scenario=SCENARIO, ai_label=LABEL, now=lambda: NOW)
