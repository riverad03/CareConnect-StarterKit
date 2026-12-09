"""The followup function: exactly-once effect, context, failure handling, logging (requirements 2-6)."""

from __future__ import annotations

import json

import pytest
from conftest import (ATTRIBUTES, CODE_NO_TASKS, CODE_TWO_TASKS, CODE_WITH_TASKS, UNKNOWN_CODE, FakeGenesys,
                      make_event)

from careconnect_lib.genesys import GenesysError
from followup import handler
from followup.handler import process


def test_creates_one_workitem_per_task_with_only_contract_fields(runtime, genesys):
    result = process(make_event(CODE_WITH_TASKS, conversation_id="0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"), runtime)
    assert result["outcome"] == "created" and result["tasks_created"] == 1
    (workitem,) = genesys.workitems.values()
    assert workitem["name"] == "Trace the parcel"
    assert workitem["dateDue"] == "2026-10-29T15:04:05Z"
    assert workitem["typeId"] == runtime.config["worktype_id"] and workitem["workbinId"] == runtime.config["workbin_id"]
    assert "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d" in workitem["description"]
    assert "Intent: track_parcel" in workitem["description"] and "verified: yes" in workitem["description"]
    body = json.dumps(workitem)
    assert ATTRIBUTES["careconnect.patient_ref"] not in body and "Alexandra" not in body


def test_two_tasks(runtime, genesys):
    assert process(make_event(CODE_TWO_TASKS), runtime)["tasks_created"] == 2
    assert sorted(w["name"] for w in genesys.workitems.values()) == ["File carrier claim", "Issue refund"]


def test_duplicate_delivery_has_no_effect(runtime, genesys, events):
    event = make_event(CODE_WITH_TASKS)
    process(event, runtime)
    again = process(dict(event, event_id="another-delivery"), runtime)
    assert again["outcome"] == "duplicate"
    assert len(genesys.workitems) == 1 and len(events.entries) == 1


def test_code_without_tasks_creates_nothing_and_publishes_nothing(runtime, genesys, events):
    result = process(make_event(CODE_NO_TASKS), runtime)
    assert result["outcome"] == "created" and genesys.workitems == {} and events.entries == []
    assert genesys.calls == []  # no need to read the conversation
    assert process(make_event(CODE_NO_TASKS, conversation_id=None), runtime)["outcome"] == "created"


def test_unknown_code_is_ignored(runtime, genesys):
    assert process(make_event(UNKNOWN_CODE), runtime)["outcome"] == "ignored"
    assert genesys.calls == []


def test_invalid_event_is_not_retried(runtime, genesys):
    event = make_event(CODE_WITH_TASKS)
    event["wrapup_notes"] = "free text"
    assert process(event, runtime)["outcome"] == "invalid_event"
    assert process({"nope": 1}, runtime)["outcome"] == "invalid_event"
    assert genesys.calls == []


def test_missing_participant_data_still_creates_tasks(runtime, dynamodb, events):
    runtime.genesys = FakeGenesys(attributes={})
    process(make_event(CODE_WITH_TASKS), runtime)
    (workitem,) = runtime.genesys.workitems.values()
    assert "Intent: unknown" in workitem["description"] and "verified: no" in workitem["description"]


def test_genesys_failure_raises_so_lambda_retries(runtime, genesys):
    genesys.fail_attributes = True
    with pytest.raises(GenesysError):
        process(make_event(CODE_WITH_TASKS), runtime)


def test_retry_after_partial_failure_creates_only_the_missing_task(runtime, genesys):
    event = make_event(CODE_TWO_TASKS)
    genesys.fail_create_after = 1
    with pytest.raises(GenesysError):
        process(event, runtime)
    assert len(genesys.workitems) == 1
    genesys.fail_create_after = None
    result = process(event, runtime)
    assert result["outcome"] == "resumed" and result["tasks_created"] == 1
    assert len(genesys.workitems) == 2
    assert process(event, runtime)["outcome"] == "duplicate"


def test_crash_after_create_before_record_reuses_workitem_by_tag(runtime, genesys, monkeypatch):
    event = make_event(CODE_WITH_TASKS)
    original = runtime.store.finish_task

    def crash(*args, **kwargs):
        raise RuntimeError("lost the response")

    monkeypatch.setattr(runtime.store, "finish_task", crash)
    with pytest.raises(RuntimeError):
        process(event, runtime)
    assert len(genesys.workitems) == 1
    monkeypatch.setattr(runtime.store, "finish_task", original)
    result = process(event, runtime)
    assert result["tasks_created"] == 0 and len(genesys.workitems) == 1
    assert ("query_workitems", "/api/v2/taskmanagement/workitems/query") in genesys.calls


def test_publish_failure_retries_publish_once_without_new_tasks(runtime, genesys, events):
    event = make_event(CODE_WITH_TASKS)
    events.fail = True
    with pytest.raises(RuntimeError):
        process(event, runtime)
    events.fail = False
    process(event, runtime)
    assert len(genesys.workitems) == 1 and len(events.entries) == 1


def test_followup_planned_event_contract(runtime, genesys, events):
    event = make_event(CODE_WITH_TASKS)
    process(event, runtime)
    (entry,) = events.entries
    assert entry["Source"] == "careconnect.followup" and entry["DetailType"] == "FollowUpPlanned"
    assert entry["EventBusName"] == runtime.config["followup_bus"]
    detail = json.loads(entry["Detail"])
    assert detail["wrapup_key"] == "parcel_lost"
    assert detail["task_workitem_ids"] == list(genesys.workitems)
    assert detail["reminders"] == [{"template_id": "parcel_update", "send_at": "2026-10-30T15:04:05Z"}]
    assert detail["planned_at"] == "2026-10-28T15:05:00Z"
    handler.validate(handler.schema("followup_planned"), detail)


def test_no_reminders_no_event(runtime, events):
    process(make_event(CODE_TWO_TASKS), runtime)
    assert events.entries == []


def test_logs_hold_ids_and_outcomes_only(runtime, capsys, genesys):
    process(make_event(CODE_WITH_TASKS), runtime)
    genesys.fail_attributes = True
    with pytest.raises(GenesysError):
        process(make_event(CODE_TWO_TASKS), runtime)
    out = capsys.readouterr().out
    records = [json.loads(line) for line in out.splitlines()]
    assert {r["event"] for r in records} >= {"workitem_created", "followup", "followup_failed"}
    for forbidden in (ATTRIBUTES["careconnect.patient_ref"], "Alexandra", "Trace the parcel", "Patient verified"):
        assert forbidden not in out
    failed = next(r for r in records if r["event"] == "followup_failed")
    assert failed["error_type"] == "GenesysError" and "dropped_fields" not in failed
