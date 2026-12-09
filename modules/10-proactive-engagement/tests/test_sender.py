"""Sender: one delivery per reminder on the configured channel, nothing sensitive in logs (requirement 3)."""

from __future__ import annotations

import json

import pytest

from conftest import FIRST_NAME, PATIENT_REF, PHONE, due_payload, followup_planned, make_send_rt
from reminders import planner, sender


def planned(plan_rt, scheduler) -> dict:
    planner.process(followup_planned(), plan_rt)
    return due_payload(scheduler)


def test_open_messaging_delivery(plan_rt, send_rt, scheduler, genesys):
    out = sender.process(planned(plan_rt, scheduler), send_rt)
    assert out["outcome"] == "sent"
    ((path, body),) = genesys.posts
    assert path == "/api/v2/conversations/messages/agentless"
    assert body == {"fromAddress": "5e8d5ad6-449b-4c59-8c49-08ed8ae22b73", "toAddress": "careconnect-test-inbox",
                    "toAddressMessengerType": "open", "textBody": "Hi Robin, your parcel is on its way."}


def test_sends_once(plan_rt, send_rt, scheduler, genesys):
    due = planned(plan_rt, scheduler)
    sender.process(due, send_rt)
    assert sender.process(due, send_rt) == {"outcome": "duplicate"}
    assert len(genesys.posts) == 1


def test_failure_before_genesys_accepts_allows_a_retry(plan_rt, send_rt, scheduler, genesys):
    due = planned(plan_rt, scheduler)
    genesys.fail_post = 503
    with pytest.raises(Exception):
        sender.process(due, send_rt)
    genesys.fail_post = None
    assert sender.process(due, send_rt)["outcome"] == "sent"
    assert len(genesys.posts) == 1


def test_crash_after_genesys_accepted_never_sends_twice(plan_rt, send_rt, scheduler, genesys, monkeypatch):
    due = planned(plan_rt, scheduler)
    monkeypatch.setattr(send_rt.store, "mark_sent", lambda name: (_ for _ in ()).throw(RuntimeError("table unavailable")))
    with pytest.raises(RuntimeError):
        sender.process(due, send_rt)
    monkeypatch.undo()
    with pytest.raises(RuntimeError, match="not sending again"):
        sender.process(due, send_rt)
    assert len(genesys.posts) == 1


def test_sms_uses_the_patient_phone_or_the_demo_recipient(plan_rt, scheduler, genesys):
    rt = make_send_rt(plan_rt, genesys, "sms")
    due = planned(plan_rt, scheduler)
    sender.process(due, rt)
    assert genesys.posts[-1][1]["toAddress"] == PHONE
    assert genesys.posts[-1][1]["toAddressMessengerType"] == "sms"


def test_demo_recipient_replaces_the_address(plan_rt, scheduler, genesys):
    plan_rt.config["demo_recipient"] = "+15555550111"
    rt = make_send_rt(plan_rt, genesys, "sms")
    sender.process(planned(plan_rt, scheduler), rt)
    assert genesys.posts[-1][1]["toAddress"] == "+15555550111"


def test_no_address_is_skipped_once(plan_rt, scheduler, genesys, ehr):
    ehr.phone = None
    rt = make_send_rt(plan_rt, genesys, "sms")
    due = planned(plan_rt, scheduler)
    assert sender.process(due, rt) == {"outcome": "skipped", "reason_code": "no_address"}
    assert sender.process(due, rt) == {"outcome": "duplicate"}
    assert genesys.posts == []


def test_unknown_grant_is_skipped(plan_rt, send_rt, scheduler, ehr, genesys):
    due = planned(plan_rt, scheduler)
    ehr.grants.clear()
    assert sender.process(due, send_rt)["reason_code"] == "grant_not_found"
    assert genesys.posts == []


def test_templates_only_get_the_first_name():
    assert sender.fill("Hi {first_name}, code {patient_id}{birth_date}.", "Robin") == "Hi Robin, code ."


def test_voice_adds_a_contact_and_schedules_cleanup(plan_rt, scheduler, genesys):
    rt = make_send_rt(plan_rt, genesys, "voice")
    due = planned(plan_rt, scheduler)
    assert sender.process(due, rt)["outcome"] == "sent"
    ((path, body),) = genesys.posts
    assert path.endswith("/contacts?priority=true")
    assert body[0]["id"] == due["schedule_name"]
    assert body[0]["data"] == {"reminder_id": due["schedule_name"], "phone": PHONE, "message": "Hi Robin, your parcel is on its way."}
    cleanup = [s for name, s in scheduler.schedules.items() if name.startswith("cx-")]
    assert len(cleanup) == 1 and json.loads(cleanup[0]["Target"]["Input"])["action"] == "cleanup_contact"


def test_voice_cleanup_waits_for_the_call_result(plan_rt, scheduler, genesys):
    rt = make_send_rt(plan_rt, genesys, "voice")
    due = planned(plan_rt, scheduler)
    sender.process(due, rt)
    cleanup = {"schema_version": "1", "action": "cleanup_contact", "schedule_name": due["schedule_name"], "attempt": 0}
    assert sender.process(cleanup, rt) == {"outcome": "pending"}
    assert any(name.endswith("-1") for name in scheduler.schedules)   # retry scheduled under a new name
    genesys.contacts[due["schedule_name"]]["callRecords"] = {"phone": {"lastResult": "ININ-OUTBOUND-CONTACT-REACHED"}}
    assert sender.process({**cleanup, "attempt": 1}, rt) == {"outcome": "deleted"}
    assert sender.process({**cleanup, "attempt": 2}, rt) == {"outcome": "gone"}


def test_logs_hold_no_names_addresses_or_text(plan_rt, scheduler, genesys, capsys):
    rt = make_send_rt(plan_rt, genesys, "voice")
    due = planned(plan_rt, scheduler)
    sender.process(due, rt)
    out = capsys.readouterr().out
    assert out
    for value in (FIRST_NAME, PHONE, PATIENT_REF, "parcel is on its way", due["grant_id"]):
        assert value not in out


def test_invalid_payload_is_dropped(send_rt, genesys):
    assert sender.process({"schema_version": "1", "action": "send", "schedule_name": "nope"}, send_rt) == {"outcome": "invalid_event"}
    assert genesys.posts == []
