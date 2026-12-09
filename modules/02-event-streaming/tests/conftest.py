"""Shared fixtures for module 02 tests.

Self-contained: a non-healthcare test story, a moto DynamoDB table and a fake
Genesys Cloud client. Nothing here reads the scenario pack, so the tests pass
in a copy of this folder outside the repo (copy-out, eval E2).
"""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from followup.handler import Runtime
from followup.store import FollowupStore

TABLE = "careconnect-test-02-followup"
NOW = datetime(2026, 10, 28, 15, 5, tzinfo=timezone.utc)
# Wrap-up submitted at 2026-10-28T15:04:05.123Z, as Genesys sends it (epoch milliseconds).
WRAPPED_UP_MS = int(datetime(2026, 10, 28, 15, 4, 5, 123000, tzinfo=timezone.utc).timestamp() * 1000)

CODE_WITH_TASKS = "2d9c5e8a-4b6f-4c0d-9e3a-7f8b9c0d1e2f"
CODE_TWO_TASKS = "2d9c5e8a-4b6f-4c0d-9e3a-7f8b9c0d1e30"
CODE_NO_TASKS = "2d9c5e8a-4b6f-4c0d-9e3a-7f8b9c0d1e31"
UNKNOWN_CODE = "9f9f9f9f-4b6f-4c0d-9e3a-7f8b9c0d1e2f"

# A deliberately non-healthcare story: module code must work for any scenario.
CONFIG = {
    "wrapup_codes": {
        CODE_WITH_TASKS: {"key": "parcel_lost", "tasks": [{"id": "trace_parcel", "title": "Trace the parcel", "due_in_hours": 24}],
                          "reminders": [{"template": "parcel_update", "send_after_hours": 48}]},
        CODE_TWO_TASKS: {"key": "parcel_damaged", "tasks": [
            {"id": "refund", "title": "Issue refund", "due_in_hours": 4},
            {"id": "carrier_claim", "title": "File carrier claim", "due_in_hours": 72}], "reminders": []},
        CODE_NO_TASKS: {"key": "question_answered", "tasks": [], "reminders": []},
    },
    "unknown_wrap_up_code": "ignore",
    "worktype_id": "6a3b9c2e-8f0d-4a4b-9c7e-1d2f3a4b5c6d",
    "workbin_id": "7b4c0d3f-9a1e-4b5c-8d8f-2e3a4b5c6d7e",
    "genesys_region": "us-west-2",
    "genesys_credentials": "unused-in-tests",  # tests inject a fake Genesys client
    "followup_bus": "careconnect-test-02-followup",
    "idempotency_ttl_days": 7,
}

# Synthetic participant data, including keys the module must never read.
ATTRIBUTES = {
    "careconnect.intent": "track_parcel",
    "careconnect.verified": "true",
    "careconnect.patient_ref": "pr_SYNTHETICREF000000000000000000000",
    "context.firstName": "Alexandra",
}


def make_event(code: str = CODE_WITH_TASKS, conversation_id: str | None = None, **overrides) -> dict:
    event = {
        "event_id": str(uuid.uuid4()),
        "conversation_id": conversation_id or str(uuid.uuid4()),
        "participant_id": "1c8b4d7f-3a5e-4b9c-8d2f-6e7a8b9c0d1e",
        "wrapup_code_id": code,
        "event_time_ms": WRAPPED_UP_MS,
    }
    event.update(overrides)
    return event


class FakeGenesys:
    """Records calls; behaves like the Platform API for the endpoints module 02 uses."""

    def __init__(self, attributes: dict | None = None):
        self.attributes = dict(ATTRIBUTES if attributes is None else attributes)
        self.workitems: dict[str, dict] = {}
        self.fail_create_after: int | None = None   # raise on the Nth+1 create
        self.fail_attributes = False
        self.calls: list[tuple[str, str]] = []

    def get_participant_attributes(self, conversation_id, keys):
        self.calls.append(("attributes", conversation_id))
        if self.fail_attributes:
            from careconnect_lib.genesys import GenesysError
            raise GenesysError(503, "get_conversation")
        return {k: v for k, v in self.attributes.items() if k in set(keys)}

    def post(self, path, body, operation="post"):
        self.calls.append((operation, path))
        if path.endswith("/workitems"):
            if self.fail_create_after is not None and len(self.workitems) >= self.fail_create_after:
                from careconnect_lib.genesys import GenesysError
                raise GenesysError(503, operation)
            workitem_id = str(uuid.uuid4())
            self.workitems[workitem_id] = copy.deepcopy(body)
            return {"id": workitem_id}
        if path.endswith("/workitems/query"):
            tag = next(f["values"][0] for f in body["filters"] if f["name"] == "externalTag")
            return {"entities": [{"id": i} for i, w in self.workitems.items() if w["externalTag"] == tag]}
        raise AssertionError(f"unexpected POST {path}")


class FakeEvents:
    def __init__(self):
        self.entries: list[dict] = []
        self.fail = False

    def __call__(self, entries):
        if self.fail:
            raise RuntimeError("events unavailable")
        self.entries.extend(entries)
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
def genesys():
    return FakeGenesys()


@pytest.fixture
def events():
    return FakeEvents()


@pytest.fixture
def runtime(dynamodb, genesys, events) -> Runtime:
    return Runtime(config=copy.deepcopy(CONFIG), store=FollowupStore(TABLE, dynamodb), genesys=genesys,
                   put_events=events, now=lambda: NOW)
