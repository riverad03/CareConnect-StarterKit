"""Planning: which tasks and reminders a wrap-up produces (requirements 2 and 5)."""

from __future__ import annotations

from conftest import CODE_NO_TASKS, CODE_TWO_TASKS, CODE_WITH_TASKS, CONFIG, UNKNOWN_CODE, make_event

from followup import planner


def test_tasks_and_reminders_from_configuration():
    plan = planner.plan(make_event(CODE_WITH_TASKS), CONFIG)
    assert plan.wrapup_key == "parcel_lost"
    assert [(t.task_id, t.title, t.date_due) for t in plan.tasks] == [("trace_parcel", "Trace the parcel", "2026-10-29T15:04:05Z")]
    assert [(r.template_id, r.send_at) for r in plan.reminders] == [("parcel_update", "2026-10-30T15:04:05Z")]


def test_one_task_per_configured_task():
    plan = planner.plan(make_event(CODE_TWO_TASKS), CONFIG)
    assert [t.date_due for t in plan.tasks] == ["2026-10-28T19:04:05Z", "2026-10-31T15:04:05Z"]
    assert plan.reminders == []


def test_code_without_tasks_plans_nothing():
    plan = planner.plan(make_event(CODE_NO_TASKS), CONFIG)
    assert plan.wrapup_key == "question_answered" and plan.tasks == [] and plan.reminders == []


def test_unknown_code_is_none():
    assert planner.plan(make_event(UNKNOWN_CODE), CONFIG) is None


def test_due_time_is_capped_at_genesys_limit():
    config = {"wrapup_codes": {CODE_WITH_TASKS: {"key": "k", "tasks": [{"id": "t", "title": "Long task", "due_in_hours": 99999}]}}}
    plan = planner.plan(make_event(CODE_WITH_TASKS), config)
    assert plan.tasks[0].date_due == "2027-10-28T15:04:05Z"


def test_epoch_milliseconds_become_utc_seconds():
    assert planner.iso(planner.from_epoch_ms(1793199845999)) == "2026-10-28T15:04:05Z"
    plan = planner.plan(make_event(CODE_WITH_TASKS, event_time_ms=1793199845000), CONFIG)
    assert plan.tasks[0].date_due == "2026-10-29T15:04:05Z"


def test_external_tag_is_stable_and_task_specific():
    a = planner.external_tag("c", "p", "t1")
    assert a == planner.external_tag("c", "p", "t1")
    assert a != planner.external_tag("c", "p", "t2")
    assert a.startswith("cc-") and len(a) == 35


def test_description_is_neutral():
    text = planner.workitem_description("c-1", "track_parcel", False)
    assert text == "Follow-up for conversation c-1. Intent: track_parcel. Patient verified: no. Created by CareConnect step 7."
