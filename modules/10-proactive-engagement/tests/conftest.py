"""Shared fixtures for module 10 tests.

Self-contained: a non-healthcare test story, a moto DynamoDB table, and fakes
for Genesys Cloud, EventBridge Scheduler and module 08's follow-up function.
Nothing here reads the scenario pack, so the tests pass in a copy of this
folder outside the repo (copy-out, eval E2).
"""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from reminders import planner, sender
from reminders.ehr import FollowupGrants
from reminders.senders import make_sender
from reminders.store import ReminderStore

TABLE = "careconnect-test-10-reminders"
NOW = datetime(2026, 10, 29, 15, 0, tzinfo=timezone.utc)
CONVERSATION = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
PARTICIPANT = "1c8b4d7f-3a5e-4b9c-8d2f-6e7a8b9c0d1e"
PATIENT_REF = "pr_SYNTHETICREF000000000000000000000"
GRANT = "fg_SYNTHETICGRANT0000000000000000000"[:35]

# Synthetic recipient for tests only (a reserved 555 number).
FIRST_NAME = "Robin"
PHONE = "+15555550100"

# A deliberately non-healthcare story: module code must work for any scenario.
CONFIG = {
    "deployment": "test",
    "channel": "open_messaging",
    "templates": {"parcel_update": "Hi {first_name}, your parcel is on its way.",
                  "sneaky": "Hi {first_name}, your code is {patient_id}{birth_date}."},
    "contact_hours": {"timezone": "America/New_York", "start": "09:00", "end": "20:00"},
    "demo_delay_minutes": None,
    "demo_recipient": None,
    "schedule_group": "careconnect-test-10",
    "sender_function_arn": "arn:aws:lambda:REGION:ACCOUNT:function:careconnect-test-10-sender",
    "scheduler_role_arn": "arn:aws:iam::ACCOUNT:role/careconnect-test-10-scheduler",
    "dead_letter_queue_arn": "arn:aws:sqs:REGION:ACCOUNT:careconnect-test-10-dlq",
    "kms_key_arn": "arn:aws:kms:REGION:ACCOUNT:key/test",
    "followup_function": "careconnect-test-08-ehr-followup",
    "genesys_region": "us-west-2",
    "genesys_credentials": "unused-in-tests",
    "open_messaging_integration_id": "5e8d5ad6-449b-4c59-8c49-08ed8ae22b73",
    "inbox_address": "careconnect-test-inbox",
    "sms_from_number": "+15555550199",
    "voice_contact_list_id": "ffbc5c22-a1ec-43c8-976f-3162bcde0b31",
}


def followup_planned(reminders=None, **overrides) -> dict:
    detail = {
        "schema_version": "1", "conversation_id": CONVERSATION, "participant_id": PARTICIPANT,
        "wrapup_key": "parcel_lost", "planned_at": "2026-10-29T14:59:00Z", "task_workitem_ids": [],
        "reminders": reminders or [{"template_id": "parcel_update", "send_at": "2026-10-31T14:59:00Z"}],
    }
    detail.update(overrides)
    return {"source": "careconnect.followup", "detail-type": "FollowUpPlanned", "detail": detail}


class Conflict(Exception):
    pass


class FakeScheduler:
    def __init__(self):
        self.schedules: dict[str, dict] = {}

    def __call__(self, **kwargs):
        if kwargs["Name"] in self.schedules:
            raise Conflict(kwargs["Name"])
        self.schedules[kwargs["Name"]] = kwargs
        return {"ScheduleArn": "arn:test"}


class FakeEhr:
    """Module 08's follow-up function: grants for live sessions only."""

    def __init__(self):
        self.live_refs = {PATIENT_REF}
        self.grants: dict[str, dict] = {}
        self.calls: list[dict] = []
        self.phone = PHONE

    def __call__(self, function: str, payload: dict) -> dict:
        self.calls.append(payload)
        op, data = payload["operation"], payload["input"]
        if op == "create_followup_grant":
            if data["patient_ref"] not in self.live_refs:
                return {"status": "not_found", "reason_code": "session_not_found"}
            grant_id = "fg_" + uuid.uuid4().hex[:32]
            self.grants[grant_id] = {"first_name": FIRST_NAME}
            return {"status": "granted", "grant_id": grant_id, "expires_at": "2026-11-05T15:00:00Z"}
        if op == "get_followup_contact":
            if data["grant_id"] not in self.grants:
                return {"status": "not_found", "reason_code": "grant_not_found"}
            out = {"status": "ok", "first_name": self.grants[data["grant_id"]]["first_name"]}
            if data["channel"] in ("voice", "sms"):
                if not self.phone:
                    return {"status": "not_found", "reason_code": "no_address"}
                out["address"] = self.phone
            return out
        raise AssertionError(op)


class FakeGenesys:
    """Records calls; behaves like the Platform API for the endpoints module 10 uses."""

    def __init__(self):
        self.attributes = {"careconnect.patient_ref": PATIENT_REF, "careconnect.intent": "track_parcel",
                           "context.firstName": "ShouldNotBeRead"}
        self.posts: list[tuple[str, object]] = []
        self.deletes: list[str] = []
        self.contacts: dict[str, dict] = {}
        self.fail_post: int | None = None

    def get_participant_attributes(self, conversation_id, keys):
        return {k: v for k, v in self.attributes.items() if k in set(keys)}

    def post(self, path, body, operation="post"):
        if self.fail_post:
            from careconnect_lib.genesys import GenesysError
            raise GenesysError(self.fail_post, operation)
        self.posts.append((path, copy.deepcopy(body)))
        if "/contacts" in path:
            for c in body:
                self.contacts[c["id"]] = {"id": c["id"], "data": c["data"], "callRecords": {}}
            return body
        return {"id": str(uuid.uuid4()), "conversationId": str(uuid.uuid4()), "messengerType": body["toAddressMessengerType"]}

    def get(self, path, operation="get"):
        contact_id = path.rsplit("/", 1)[-1]
        if contact_id not in self.contacts:
            from careconnect_lib.genesys import GenesysError
            raise GenesysError(404, operation)
        return self.contacts[contact_id]

    def request(self, method, path, body=None, operation="request"):
        assert method == "DELETE"
        self.deletes.append(path)
        self.contacts.pop(path.rsplit("/", 1)[-1], None)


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
def cfg() -> dict:
    return copy.deepcopy(CONFIG)


@pytest.fixture
def ehr():
    return FakeEhr()


@pytest.fixture
def genesys():
    return FakeGenesys()


@pytest.fixture
def scheduler():
    return FakeScheduler()


@pytest.fixture
def plan_rt(dynamodb, cfg, genesys, ehr, scheduler) -> planner.Runtime:
    return planner.Runtime(config=cfg, store=ReminderStore(TABLE, dynamodb), genesys=genesys,
                           grants=FollowupGrants(cfg["followup_function"], ehr), create_schedule=scheduler,
                           conflict=Conflict, now=lambda: NOW)


def make_send_rt(plan_rt: planner.Runtime, genesys, channel: str = "open_messaging") -> sender.Runtime:
    cfg = plan_rt.config
    cfg["channel"] = channel
    return sender.Runtime(config=cfg, store=plan_rt.store, grants=plan_rt.grants,
                          sender=make_sender(channel, genesys, cfg), planner=plan_rt, now=lambda: NOW)


@pytest.fixture
def send_rt(plan_rt, genesys) -> sender.Runtime:
    return make_send_rt(plan_rt, genesys)


def due_payload(scheduler: FakeScheduler) -> dict:
    import json

    return json.loads(next(iter(scheduler.schedules.values()))["Target"]["Input"])
