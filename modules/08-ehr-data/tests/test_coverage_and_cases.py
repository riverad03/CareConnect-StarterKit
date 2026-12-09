"""Coverage summary and benefits cases (module 04, prior authorization).

Runs against the DynamoDB backend and the FHIR double, like test_operations.
"""

from __future__ import annotations

import json

import pytest

from conftest import CONFIG, NOW, sensitive_tokens
from ehr import fhir, handler
from ehr import operations as ops
from ehr.operations import Settings

ALEX = {"family_name": "Testerson", "birth_date": "1970-05-06"}


def ref(backend, settings, postal_code):
    family, birth = (("Müller-O'Dwyer", "1985-12-01") if postal_code == "02139" else (ALEX["family_name"], ALEX["birth_date"]))
    result = ops.verify_patient({"family_name": family, "birth_date": birth, "postal_code": postal_code}, backend, settings, NOW)
    assert result["status"] == "matched"
    return result["patient_ref"]


def coverage(backend, settings, patient_ref):
    return ops.get_coverage_summary({"patient_ref": patient_ref}, backend, settings, NOW)


# ------------------------------------------------------------------ get_coverage_summary

def test_mapped_payer_and_facts(backend, settings):
    result = coverage(backend, settings, ref(backend, settings, "01906"))
    # fact_two's only condition is refuted, so it doesn't count.
    assert result == {"status": "ok", "plan_id": "plan_a",
                      "facts": [{"id": "fact_one", "present": True}, {"id": "fact_two", "present": False}]}


def test_unmapped_payer_uses_default_plan(backend, settings):
    result = coverage(backend, settings, ref(backend, settings, "01702"))
    assert result == {"status": "ok", "plan_id": "plan_b",
                      "facts": [{"id": "fact_one", "present": False}, {"id": "fact_two", "present": False}]}


def test_no_coverage_uses_no_coverage_plan(backend, settings):
    settings.prior_authorization["no_coverage_plan"] = "none"
    assert coverage(backend, settings, ref(backend, settings, "02139"))["plan_id"] == "none"


def test_no_coverage_without_setting_uses_default(backend, settings):
    assert coverage(backend, settings, ref(backend, settings, "02139"))["plan_id"] == "plan_b"


def test_coverage_needs_a_session(backend, settings):
    assert coverage(backend, settings, "pr_" + "x" * 32) == {"status": "not_found", "reason_code": "session_not_found"}


def test_coverage_not_configured(backend, settings):
    settings.prior_authorization = {}
    result = coverage(backend, settings, ref(backend, settings, "01906"))
    assert result == {"status": "not_found", "reason_code": "coverage_not_configured"}


def test_coverage_output_has_no_payer_names_or_codes(backend, settings):
    text = json.dumps(coverage(backend, settings, ref(backend, settings, "01906")))
    for token in sensitive_tokens():
        assert token not in text


def test_coverage_output_matches_the_contract(backend, settings):
    output = coverage(backend, settings, ref(backend, settings, "01906"))
    handler.validate(handler.schema("get_coverage_summary", "output"), output)


def test_coverage_is_a_read_and_not_a_write():
    assert "get_coverage_summary" in ops.READ_OPERATIONS
    assert "prepare_case" in ops.WRITE_OPERATIONS and "prepare_case" not in ops.READ_OPERATIONS


# ------------------------------------------------------------------ prepare_case / confirm_change

def record(backend, settings, patient_ref, procedure_id="scan", determination="required"):
    """What module 04's bridge does after its agent decides."""
    return ops.record_coverage_check({"patient_ref": patient_ref, "procedure_id": procedure_id,
                                      "determination": determination}, backend, settings, NOW)


def prepare(backend, settings, patient_ref, procedure_id="scan", determination="required", checked=True, **extra):
    if checked and procedure_id == "scan":
        record(backend, settings, patient_ref, procedure_id, determination)
    data = {"patient_ref": patient_ref, "procedure_id": procedure_id, "determination": determination, **extra}
    return ops.prepare_case(data, backend, settings, NOW)


def confirm(backend, settings, patient_ref, confirmation_id, yes=True):
    data = {"patient_ref": patient_ref, "confirmation_id": confirmation_id, "patient_confirmed": yes}
    return ops.confirm_change(data, backend, settings, NOW)


def tasks(backend, settings, patient_ref):
    patient_id = backend.get_session(patient_ref, int(NOW.timestamp()))
    return backend.list_resources(patient_id, "Task")


def test_prepare_case_changes_nothing(backend, settings):
    patient_ref = ref(backend, settings, "01906")
    result = prepare(backend, settings, patient_ref)
    assert result["status"] == "ready"
    assert result["summary"] == "Someone will follow up about a test scan. Open it?"
    assert tasks(backend, settings, patient_ref) == []


def test_confirmed_case_creates_one_stand_in_task(backend, settings):
    patient_ref = ref(backend, settings, "01906")
    prepared = prepare(backend, settings, patient_ref, conversation_id="00000000-0000-4000-8000-000000000000")
    applied = confirm(backend, settings, patient_ref, prepared["confirmation_id"])
    assert applied["status"] == "applied"
    [task] = tasks(backend, settings, patient_ref)
    assert task["id"] == applied["record_id"]
    assert task["status"] == "requested" and task["intent"] == "order"
    assert fhir.DEMO_STAND_IN_TAG in task["meta"]["tag"] and fhir.is_tagged(task)
    assert task["focus"]["identifier"]["value"] == "scan"
    # Follow-up can trace the case to its plan, result and conversation (requirement 3.4 of module 04).
    assert fhir.case_input(task, "plan") == "plan_a"
    assert fhir.case_input(task, "determination") == "required"
    assert fhir.case_input(task, "conversation") == "00000000-0000-4000-8000-000000000000"
    assert fhir.task_identifier(task, fhir.CORRELATION_SYSTEM) == ops.correlation_key(prepared["confirmation_id"])
    assert not fhir.task_identifier(task, fhir.EXTERNAL_CASE_SYSTEM)  # no connector


def test_case_needs_the_recorded_check(backend, settings):
    patient_ref = ref(backend, settings, "01906")
    # No check recorded for this session: a determination supplied by the AVA alone isn't enough.
    assert prepare(backend, settings, patient_ref, checked=False) == {
        "status": "not_eligible", "reason_code": "no_matching_check"}
    # A check was recorded, but with a different result than the one the AVA passes.
    record(backend, settings, patient_ref, determination="not_required")
    assert prepare(backend, settings, patient_ref, checked=False) == {
        "status": "not_eligible", "reason_code": "no_matching_check"}
    assert prepare(backend, settings, patient_ref)["status"] == "ready"


def test_recorded_check_needs_a_session_and_a_known_procedure(backend, settings):
    assert record(backend, settings, "pr_" + "x" * 32) == {"status": "not_found", "reason_code": "session_not_found"}
    patient_ref = ref(backend, settings, "01906")
    assert record(backend, settings, patient_ref, procedure_id="unknown") == {
        "status": "not_found", "reason_code": "unknown_procedure"}


def test_case_needs_explicit_yes(backend, settings):
    patient_ref = ref(backend, settings, "01906")
    prepared = prepare(backend, settings, patient_ref)
    assert confirm(backend, settings, patient_ref, prepared["confirmation_id"], yes=False) == {
        "status": "rejected", "reason_code": "not_confirmed"}
    assert tasks(backend, settings, patient_ref) == []


def test_second_case_for_same_procedure_is_refused(backend, settings):
    patient_ref = ref(backend, settings, "01906")
    first = prepare(backend, settings, patient_ref)
    second = prepare(backend, settings, patient_ref)  # prepared before the first is confirmed
    assert confirm(backend, settings, patient_ref, first["confirmation_id"])["status"] == "applied"
    assert prepare(backend, settings, patient_ref) == {"status": "not_eligible", "reason_code": "already_requested"}
    assert confirm(backend, settings, patient_ref, second["confirmation_id"]) == {
        "status": "rejected", "reason_code": "already_requested"}
    assert len(tasks(backend, settings, patient_ref)) == 1


@pytest.mark.parametrize("procedure_id, determination, expected", [
    ("unknown", "required", {"status": "not_found", "reason_code": "unknown_procedure"}),
    ("scan", "not_required", {"status": "not_eligible", "reason_code": "case_not_offered"}),
])
def test_case_not_offered(backend, settings, procedure_id, determination, expected):
    patient_ref = ref(backend, settings, "01906")
    assert prepare(backend, settings, patient_ref, procedure_id, determination) == expected


def test_case_needs_a_session(backend, settings):
    assert prepare(backend, settings, "pr_" + "x" * 32) == {"status": "not_found", "reason_code": "session_not_found"}


# ------------------------------------------------------------------ case sink (ServiceNow connector)

def test_case_sink_gets_labels_only_and_number_is_the_record_id(backend, settings):
    sent = []
    settings.case_sink = lambda request: sent.append(request) or "CS0001001"
    patient_ref = ref(backend, settings, "01906")
    prepared = prepare(backend, settings, patient_ref, conversation_id="00000000-0000-4000-8000-000000000000")
    applied = confirm(backend, settings, patient_ref, prepared["confirmation_id"])
    assert applied == {"status": "applied", "record_id": "CS0001001"}
    assert sent == [{
        "correlation_id": ops.correlation_key(prepared["confirmation_id"]), "case_label": "Test case (stand-in)",
        "procedure": "a test scan", "plan": "Test Plan A", "determination": "required",
        "conversation_id": "00000000-0000-4000-8000-000000000000",
    }]
    text = json.dumps(sent)
    assert prepared["confirmation_id"] not in text           # a usable confirmation never leaves AWS
    for token in sensitive_tokens():
        assert token not in text
    [task] = tasks(backend, settings, patient_ref)
    assert fhir.task_identifier(task, fhir.EXTERNAL_CASE_SYSTEM) == "CS0001001"


def test_case_sink_failure_is_resumed_by_a_retry(backend, settings):
    def failing(request):
        raise RuntimeError("connector down")

    settings.case_sink = failing
    patient_ref = ref(backend, settings, "01906")
    prepared = prepare(backend, settings, patient_ref)
    with pytest.raises(RuntimeError):
        confirm(backend, settings, patient_ref, prepared["confirmation_id"])
    [task] = tasks(backend, settings, patient_ref)          # the patient's yes is kept in the EHR
    assert not fhir.task_identifier(task, fhir.EXTERNAL_CASE_SYSTEM)
    sent = []
    settings.case_sink = lambda request: sent.append(request) or "CS0001002"
    assert confirm(backend, settings, patient_ref, prepared["confirmation_id"]) == {"status": "applied", "record_id": "CS0001002"}
    assert confirm(backend, settings, patient_ref, prepared["confirmation_id"]) == {"status": "applied", "record_id": "CS0001002"}
    assert len(sent) == 1                                     # a later retry doesn't open a second case
    [task] = tasks(backend, settings, patient_ref)
    assert fhir.task_identifier(task, fhir.EXTERNAL_CASE_SYSTEM) == "CS0001002"


def test_rejected_confirmation_never_opens_an_external_case(backend, settings):
    sent = []
    settings.case_sink = lambda request: sent.append(request) or f"CS000100{len(sent)}"
    patient_ref = ref(backend, settings, "01906")
    first = prepare(backend, settings, patient_ref)
    second = prepare(backend, settings, patient_ref)       # prepared before the first is confirmed
    assert confirm(backend, settings, patient_ref, first["confirmation_id"])["status"] == "applied"
    assert confirm(backend, settings, patient_ref, second["confirmation_id"]) == {
        "status": "rejected", "reason_code": "already_requested"}
    assert len(sent) == 1 and len(tasks(backend, settings, patient_ref)) == 1


def test_coverage_operations_are_refused_over_https(monkeypatch):
    monkeypatch.setattr(handler, "_expected_api_key", lambda: "k")
    for operation, handle in (("get_coverage_summary", handler.read_handler),
                              ("record_coverage_check", handler.write_handler)):
        event = {"requestContext": {"http": {"method": "POST"}}, "headers": {"x-careconnect-key": "k"},
                 "body": json.dumps({"operation": operation, "input": {"patient_ref": "pr_" + "x" * 32}})}
        response = handle(event)
        assert response["statusCode"] == 400 and "not served" in response["body"]


def test_config_without_prior_authorization_still_loads():
    config = {k: v for k, v in CONFIG.items() if k != "prior_authorization"}
    assert Settings.from_config(config).prior_authorization == {}
