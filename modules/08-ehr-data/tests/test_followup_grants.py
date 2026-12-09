"""Follow-up grants for module 10 reminders: need a live session, expire, and return only first name and phone."""

from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import NOW
from ehr import handler, operations as ops


def alex_ref(backend, settings):
    return ops.verify_patient({"family_name": "Testerson", "birth_date": "1970-05-06", "postal_code": "01906"},
                              backend, settings, NOW)["patient_ref"]


def grant(backend, settings, ref, now=NOW):
    return ops.create_followup_grant({"patient_ref": ref}, backend, settings, now)


def contact(backend, settings, grant_id, channel="voice", now=NOW):
    return ops.get_followup_contact({"grant_id": grant_id, "channel": channel}, backend, settings, now)


def test_grant_needs_a_live_session(backend, settings):
    ref = alex_ref(backend, settings)
    assert grant(backend, settings, "pr_" + "x" * 32) == {"status": "not_found", "reason_code": "session_not_found"}
    expired = grant(backend, settings, ref, now=NOW + timedelta(minutes=61))
    assert expired["reason_code"] == "session_not_found"
    granted = grant(backend, settings, ref)
    assert granted["status"] == "granted"
    assert granted["grant_id"].startswith("fg_")
    assert granted["expires_at"] == "2026-11-03T14:00:00Z"  # 7 days


def test_grant_outlives_the_session_and_then_expires(backend, settings):
    grant_id = grant(backend, settings, alex_ref(backend, settings))["grant_id"]
    later = NOW + timedelta(days=3)
    assert ops.get_patient_context({"patient_ref": alex_ref(backend, settings)}, backend, settings, later)["status"] == "not_found"
    assert contact(backend, settings, grant_id, now=later) == {"status": "ok", "first_name": "Alex", "address": "555-010-0001"}
    assert contact(backend, settings, grant_id, now=NOW + timedelta(days=7, seconds=1)) == {
        "status": "not_found", "reason_code": "grant_not_found"}


def test_open_messaging_gets_no_address(backend, settings):
    grant_id = grant(backend, settings, alex_ref(backend, settings))["grant_id"]
    assert contact(backend, settings, grant_id, channel="open_messaging") == {"status": "ok", "first_name": "Alex"}


def test_grant_is_not_a_patient_ref(backend, settings):
    grant_id = grant(backend, settings, alex_ref(backend, settings))["grant_id"]
    # A grant can't be used where a patient_ref is expected, and the reverse.
    assert ops.get_patient_context({"patient_ref": grant_id}, backend, settings, NOW)["status"] == "not_found"
    ref = alex_ref(backend, settings)
    assert contact(backend, settings, "fg_" + ref[3:])["reason_code"] == "grant_not_found"


def test_followup_handler_refuses_https_and_other_operations(backend, settings, lambda_env):
    http_event = {"requestContext": {}, "headers": {}, "body": "{}"}
    assert handler.followup_handler(http_event)["statusCode"] == 403
    with pytest.raises(handler.UnknownOperation):
        handler.dispatch({"operation": "verify_patient", "input": {}}, ops.FOLLOWUP_OPERATIONS, backend, settings, NOW)


def test_read_and_write_functions_refuse_grant_operations(backend, settings):
    for allowed in (ops.READ_OPERATIONS, ops.WRITE_OPERATIONS):
        with pytest.raises(handler.UnknownOperation):
            handler.dispatch({"operation": "create_followup_grant", "input": {"patient_ref": "pr_" + "x" * 32}},
                             allowed, backend, settings, NOW)


def test_grant_output_validates_against_schema(backend, settings):
    ref = alex_ref(backend, settings)
    out = handler.dispatch({"operation": "create_followup_grant", "input": {"patient_ref": ref}},
                           ops.FOLLOWUP_OPERATIONS, backend, settings, NOW)
    assert set(out) == {"status", "grant_id", "expires_at"}
    out = handler.dispatch({"operation": "get_followup_contact", "input": {"grant_id": out["grant_id"], "channel": "sms"}},
                           ops.FOLLOWUP_OPERATIONS, backend, settings, NOW)
    assert set(out) == {"status", "first_name", "address"}
