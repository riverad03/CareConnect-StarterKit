"""Shared fixtures for module 06 tests.

Self-contained: synthetic utterances (no scenario pack), a moto DynamoDB table,
and fakes for Comprehend, Comprehend Medical, Genesys Cloud and EventBridge.
The tests pass in a copy of this folder outside the repo (copy-out, eval E2).
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from transcripts.analysis import Analyzer
from transcripts.handler import Runtime
from transcripts.store import TranscriptStore

TABLE = "careconnect-test-06-transcripts"
NOW = datetime(2026, 10, 29, 15, 0, tzinfo=timezone.utc)
CONV = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
OTHER_CONV = "9f9f9f9f-2f4d-4a8b-9c1e-5d6f7a8b9c0d"

# Synthetic speech for tests only.
PATIENT_LINE = "I ran out of my water pill and my ankles are swollen."
NURSE_LINE = "Thanks for calling. Let me check your prescriptions."
PATIENT_NAME_LINE = "This is Robin Testerson, born May sixth."


def utterance_event(text=PATIENT_LINE, channel="EXTERNAL", utterance_id="utt-0001", offset=4200, final=True, conversation=CONV):
    return {"detail": {"eventBody": {"conversationId": conversation, "transcripts": [{
        "utteranceId": utterance_id, "isFinal": final, "channel": channel,
        "alternatives": [{"confidence": 0.93, "offsetMs": offset, "durationMs": 2000, "transcript": text}]}]}}}


def status_event(status="SESSION_ENDED", conversation=CONV):
    return {"detail": {"eventBody": {"conversationId": conversation, "status": {"offsetMs": 60000, "status": status}}}}


class FakeComprehend:
    def __init__(self):
        self.calls = 0

    def detect_sentiment(self, Text, LanguageCode):
        self.calls += 1
        negative = "swollen" in Text or "ran out" in Text
        return {"Sentiment": "NEGATIVE" if negative else "NEUTRAL",
                "SentimentScore": {"Positive": 0.02, "Negative": 0.85 if negative else 0.05,
                                   "Neutral": 0.1 if negative else 0.9, "Mixed": 0.03 if negative else 0.03}}


class FakeMedical:
    def __init__(self):
        self.calls = 0

    def detect_entities_v2(self, Text):
        self.calls += 1
        entities = []
        if "water pill" in Text:
            entities.append({"Category": "MEDICATION", "Type": "GENERIC_NAME", "Text": "water pill", "Score": 0.82, "Traits": []})
        if "swollen" in Text:
            entities.append({"Category": "MEDICAL_CONDITION", "Type": "DX_NAME", "Text": "ankles are swollen", "Score": 0.77,
                             "Traits": [{"Name": "SYMPTOM", "Score": 0.9}]})
        if "Robin" in Text:
            entities.append({"Category": "PROTECTED_HEALTH_INFORMATION", "Type": "NAME", "Text": "Robin Testerson", "Score": 0.99, "Traits": []})
            entities.append({"Category": "MEDICATION", "Type": "BRAND_NAME", "Text": "maybe", "Score": 0.31, "Traits": []})
        return {"Entities": entities}


class FakeGenesys:
    def __init__(self):
        self.careconnect = {CONV}
        self.calls = 0

    def get_participant_attributes(self, conversation_id, keys):
        self.calls += 1
        return {"careconnect.journey_step": "5"} if conversation_id in self.careconnect else {}


class FakeEvents:
    def __init__(self):
        self.entries: list[dict] = []

    def __call__(self, entries):
        self.entries.extend(copy.deepcopy(entries))
        return {"FailedEntryCount": 0}


@pytest.fixture
def dynamodb(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}],
        )
        yield client


@pytest.fixture
def comprehend():
    return FakeComprehend()


@pytest.fixture
def medical():
    return FakeMedical()


@pytest.fixture
def genesys():
    return FakeGenesys()


@pytest.fixture
def events():
    return FakeEvents()


@pytest.fixture
def rt(dynamodb, comprehend, medical, genesys, events) -> Runtime:
    return Runtime(store=TranscriptStore(TABLE, dynamodb), analyzer=Analyzer(comprehend, medical), genesys=genesys,
                   put_events=events, bus="careconnect-test-06-insights", now=lambda: NOW)
