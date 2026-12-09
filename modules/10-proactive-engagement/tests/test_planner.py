"""Planner: FollowUpPlanned -> one schedule per reminder, exactly once, IDs only (requirements 1 and 2)."""

from __future__ import annotations

import json

import pytest

from careconnect_lib.contracts import InvalidInput
from conftest import FIRST_NAME, PATIENT_REF, PHONE, followup_planned
from reminders import planner


def test_schedules_one_per_reminder(plan_rt, scheduler, ehr):
    out = planner.process(followup_planned(), plan_rt)
    assert out == {"outcome": "scheduled", "scheduled": 1, "existing": 0}
    (schedule,) = scheduler.schedules.values()
    assert schedule["GroupName"] == "careconnect-test-10"
    assert schedule["ScheduleExpression"] == "at(2026-10-31T14:59:00)"
    assert schedule["ActionAfterCompletion"] == "DELETE"
    assert schedule["KmsKeyArn"].startswith("arn:aws:kms:")
    assert schedule["Target"]["DeadLetterConfig"]["Arn"].endswith("-dlq")
    assert [c["operation"] for c in ehr.calls] == ["create_followup_grant"]


def test_schedule_carries_ids_only(plan_rt, scheduler):
    planner.process(followup_planned(), plan_rt)
    payload_text = next(iter(scheduler.schedules.values()))["Target"]["Input"]
    payload = json.loads(payload_text)
    assert set(payload) == {"schema_version", "action", "schedule_name", "grant_id", "template_id", "conversation_id"}
    for value in (PATIENT_REF, FIRST_NAME, PHONE, "parcel is on its way"):
        assert value not in payload_text


def test_duplicate_event_schedules_nothing_and_reuses_the_grant(plan_rt, scheduler, ehr):
    planner.process(followup_planned(), plan_rt)
    out = planner.process(followup_planned(), plan_rt)
    assert out["outcome"] == "duplicate" and out["existing"] == 1
    assert len(scheduler.schedules) == 1
    assert len([c for c in ehr.calls if c["operation"] == "create_followup_grant"]) == 1


def test_demo_delay(plan_rt, scheduler):
    plan_rt.config["demo_delay_minutes"] = 2
    planner.process(followup_planned(), plan_rt)
    assert next(iter(scheduler.schedules.values()))["ScheduleExpression"] == "at(2026-10-29T15:01:00)"


def test_unverified_conversation_is_skipped(plan_rt, scheduler, genesys):
    genesys.attributes.pop("careconnect.patient_ref")
    assert planner.process(followup_planned(), plan_rt) == {"outcome": "skipped", "reason_code": "no_patient_ref"}
    assert scheduler.schedules == {}


def test_expired_session_is_skipped(plan_rt, scheduler, ehr):
    ehr.live_refs.clear()
    assert planner.process(followup_planned(), plan_rt)["reason_code"] == "session_not_found"
    assert scheduler.schedules == {}


def test_invalid_event_raises_for_the_dead_letter_queue(plan_rt, scheduler):
    bad = followup_planned()
    bad["detail"]["reminders"][0]["text"] = "Hi Robin"
    with pytest.raises(InvalidInput):
        planner.process(bad, plan_rt)
    assert scheduler.schedules == {}


def test_reads_only_the_patient_ref_attribute(plan_rt, genesys, monkeypatch):
    asked = []
    real = genesys.get_participant_attributes
    monkeypatch.setattr(genesys, "get_participant_attributes", lambda c, keys: asked.append(list(keys)) or real(c, keys))
    planner.process(followup_planned(), plan_rt)
    assert asked == [["careconnect.patient_ref"]]
