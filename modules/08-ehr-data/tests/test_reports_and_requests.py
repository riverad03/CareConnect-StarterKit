"""Report status and follow-up requests (list_diagnostic_reports, prepare_communication_request).

Fixtures are built here, never read from a scenario pack. Report status leaves
the module without values, interpretations or conclusions.
"""

from __future__ import annotations

import json

import pytest

from conftest import NOW, tag
from ehr import handler
from ehr import operations as ops

REPORTS_CONFIG = {
    "categories": ["CAT-A"],
    "ready_statuses": ["final"],
    "pending_statuses": ["registered", "preliminary"],
}
REQUESTS_CONFIG = {
    "label": "Follow-up request",
    "topics": [{"id": "topic_one", "label": "the first topic"}, {"id": "topic_two", "label": "the second topic"}],
    "summary_template": "Ask someone to contact {first_name} about {topic}",
}
HIDDEN_RESULT = "HIDDEN-RESULT-42"
HIDDEN_SUMMARY = "HIDDEN-SUMMARY"


def report(rid, status, category="CAT-A", issued=None, effective=None, interpreter=False, text=None, coding_display=None):
    resource = {
        "resourceType": "DiagnosticReport", "id": rid, "status": status,
        "category": [{"coding": [{"system": "urn:test:category", "code": category}]}],
        "code": {"coding": [{"system": "urn:test:code", "code": "1", "display": coding_display or f"Coded {rid}"}]},
        "subject": {"reference": "Patient/p-001"},
        # Content that must never leave the module.
        "conclusion": HIDDEN_SUMMARY,
        "presentedForm": [{"contentType": "text/plain", "data": "SElEREVO"}],
        "valueQuantity": {"value": 42, "unit": HIDDEN_RESULT},
    }
    if text:
        resource["code"]["text"] = text
    if issued:
        resource["issued"] = issued
    if effective:
        resource["effectiveDateTime"] = effective
    if interpreter:
        resource["resultsInterpreter"] = [{"display": "Test clinician"}]
    return tag(resource)


def ref_for_alex(backend, settings):
    result = ops.verify_patient({"family_name": "Testerson", "birth_date": "1970-05-06", "postal_code": "01906"},
                                backend, settings, NOW)
    assert result["status"] == "matched"
    return result["patient_ref"]


@pytest.fixture
def configured(backend, settings):
    settings.diagnostic_reports = json.loads(json.dumps(REPORTS_CONFIG))
    settings.communication_requests = json.loads(json.dumps(REQUESTS_CONFIG))
    return backend, settings


def add_reports(backend, *reports):
    backend.write_records("p-001", list(reports))


def list_reports(backend, settings, ref):
    return ops.list_diagnostic_reports({"patient_ref": ref}, backend, settings, NOW)


# ------------------------------------------------------------------ list_diagnostic_reports

def test_only_configured_categories_are_listed(configured):
    backend, settings = configured
    add_reports(backend, report("r-a", "final", issued="2026-10-20T09:00:00Z"),
                report("r-b", "final", category="CAT-B", issued="2026-10-21T09:00:00Z"))
    result = list_reports(backend, settings, ref_for_alex(backend, settings))
    assert result["status"] == "ok"
    assert [r["report_id"] for r in result["reports"]] == ["r-a"]


def test_ready_report_has_date_and_reviewed(configured):
    backend, settings = configured
    add_reports(backend, report("r-reviewed", "final", issued="2026-10-20T09:00:00Z", interpreter=True, text="Panel one"),
                report("r-unreviewed", "final", effective="2026-10-19T09:00:00Z"))
    reports = {r["report_id"]: r for r in list_reports(backend, settings, ref_for_alex(backend, settings))["reports"]}
    assert reports["r-reviewed"] == {"report_id": "r-reviewed", "display": "Panel one", "ready": True,
                                     "date": "2026-10-20", "reviewed": True}
    assert reports["r-unreviewed"] == {"report_id": "r-unreviewed", "display": "Coded r-unreviewed", "ready": True,
                                       "date": "2026-10-19", "reviewed": False}


def test_pending_report_has_no_date_or_reviewed(configured):
    backend, settings = configured
    add_reports(backend, report("r-pending", "preliminary", issued="2026-10-22T09:00:00Z", interpreter=True))
    [item] = list_reports(backend, settings, ref_for_alex(backend, settings))["reports"]
    assert item == {"report_id": "r-pending", "display": "Coded r-pending", "ready": False}


def test_status_outside_both_lists_is_not_listed(configured):
    backend, settings = configured
    add_reports(backend, report("r-error", "entered-in-error", issued="2026-10-22T09:00:00Z"),
                report("r-cancelled", "cancelled", issued="2026-10-22T09:00:00Z"))
    assert list_reports(backend, settings, ref_for_alex(backend, settings)) == {"status": "ok", "reports": []}


def test_report_content_never_leaks(configured):
    backend, settings = configured
    add_reports(backend, report("r-a", "final", issued="2026-10-20T09:00:00Z", interpreter=True),
                report("r-b", "registered"))
    result = list_reports(backend, settings, ref_for_alex(backend, settings))
    allowed = set(handler.schema("list_diagnostic_reports", "output")["properties"]["reports"]["items"]["properties"])
    assert all(set(r) <= allowed for r in result["reports"])
    text = json.dumps(result)
    for hidden in (HIDDEN_RESULT, HIDDEN_SUMMARY, "SElEREVO", "Test clinician", "42"):
        assert hidden not in text


def test_newest_first_at_most_ten(configured):
    backend, settings = configured
    add_reports(backend, *[report(f"r-{day:02d}", "final", issued=f"2026-10-{day:02d}T09:00:00Z") for day in range(1, 13)])
    result = list_reports(backend, settings, ref_for_alex(backend, settings))
    assert [r["report_id"] for r in result["reports"]] == [f"r-{day:02d}" for day in range(12, 2, -1)]


def test_reports_not_configured(backend, settings):
    assert list_reports(backend, settings, ref_for_alex(backend, settings)) == {"status": "not_found", "reason_code": "not_configured"}


def test_reports_need_a_session(configured):
    backend, settings = configured
    result = list_reports(backend, settings, "pr_" + "x" * 32)
    assert result == {"status": "not_found", "reason_code": "session_not_found"}


def test_report_output_matches_the_contract(configured):
    backend, settings = configured
    add_reports(backend, report("r-a", "final", issued="2026-10-20T09:00:00Z", interpreter=True, text="x" * 300))
    ref = ref_for_alex(backend, settings)
    output = handler.dispatch({"operation": "list_diagnostic_reports", "input": {"patient_ref": ref}},
                              ops.READ_OPERATIONS, backend, settings, NOW)
    assert len(output["reports"][0]["display"]) == 200


# ------------------------------------------------------------------ prepare_communication_request

def prepare(backend, settings, ref, topic_id="topic_one"):
    return ops.prepare_communication_request({"patient_ref": ref, "topic_id": topic_id}, backend, settings, NOW)


def confirm(backend, settings, ref, confirmation_id, yes=True):
    return ops.confirm_change({"patient_ref": ref, "confirmation_id": confirmation_id, "patient_confirmed": yes},
                              backend, settings, NOW)


def requests_for(backend):
    return backend.list_resources("p-001", "CommunicationRequest")


def test_prepare_request_is_ready_with_summary(configured):
    backend, settings = configured
    ready = prepare(backend, settings, ref_for_alex(backend, settings))
    assert ready["status"] == "ready"
    assert ready["summary"] == "Ask someone to contact Alex about the first topic"
    assert ready["confirmation_id"].startswith("cf_")
    assert requests_for(backend) == []   # preparing changes nothing


def test_prepare_request_unknown_topic(configured):
    backend, settings = configured
    assert prepare(backend, settings, ref_for_alex(backend, settings), "topic_nope") == {
        "status": "not_found", "reason_code": "unknown_topic"}


def test_prepare_request_not_configured(backend, settings):
    assert prepare(backend, settings, ref_for_alex(backend, settings)) == {"status": "not_found", "reason_code": "not_configured"}


def test_prepare_request_needs_a_session(configured):
    backend, settings = configured
    assert prepare(backend, settings, "pr_" + "x" * 32) == {"status": "not_found", "reason_code": "session_not_found"}


def test_confirm_request_needs_explicit_yes(configured):
    backend, settings = configured
    ref = ref_for_alex(backend, settings)
    cid = prepare(backend, settings, ref)["confirmation_id"]
    assert confirm(backend, settings, ref, cid, yes=False) == {"status": "rejected", "reason_code": "not_confirmed"}
    assert requests_for(backend) == []


def test_confirm_request_writes_one_record_and_the_guard(configured):
    backend, settings = configured
    ref = ref_for_alex(backend, settings)
    cid = prepare(backend, settings, ref)["confirmation_id"]
    applied = confirm(backend, settings, ref, cid)
    assert applied["status"] == "applied"
    [created] = requests_for(backend)
    assert created["id"] == applied["record_id"]
    assert created["meta"]["tag"][0]["code"] == "HTEST"
    assert created["status"] == "active"
    assert created["category"][0]["coding"][0]["code"] == "topic_one"
    assert created["subject"] == {"reference": "Patient/p-001"}
    assert backend.has_guard("p-001", "CommunicationRequest#topic_one")
    # One open request per topic: the same topic again is blocked, another topic is not.
    assert prepare(backend, settings, ref) == {"status": "not_eligible", "reason_code": "already_requested"}
    assert prepare(backend, settings, ref, "topic_two")["status"] == "ready"
    assert confirm(backend, settings, ref, cid) == {"status": "rejected", "reason_code": "invalid_confirmation"}


def test_two_confirmations_for_same_topic(configured):
    backend, settings = configured
    ref = ref_for_alex(backend, settings)
    first = prepare(backend, settings, ref)["confirmation_id"]
    second = prepare(backend, settings, ref)["confirmation_id"]
    assert confirm(backend, settings, ref, first)["status"] == "applied"
    assert confirm(backend, settings, ref, second) == {"status": "rejected", "reason_code": "already_requested"}
    assert len(requests_for(backend)) == 1


def test_confirm_request_topic_removed_after_prepare(configured):
    backend, settings = configured
    ref = ref_for_alex(backend, settings)
    cid = prepare(backend, settings, ref)["confirmation_id"]
    settings.communication_requests["topics"] = [{"id": "topic_two", "label": "the second topic"}]
    assert confirm(backend, settings, ref, cid) == {"status": "rejected", "reason_code": "unknown_topic"}


def test_request_output_matches_the_contract(configured):
    backend, settings = configured
    ref = ref_for_alex(backend, settings)
    output = handler.dispatch({"operation": "prepare_communication_request",
                               "input": {"patient_ref": ref, "topic_id": "topic_one"}},
                              ops.WRITE_OPERATIONS, backend, settings, NOW)
    assert output["status"] == "ready"


# ------------------------------------------------------------------ optional medication feature

def test_medication_requests_not_configured(backend, settings):
    settings.medication_requests = {}
    ref = ref_for_alex(backend, settings)
    result = ops.prepare_medication_request({"patient_ref": ref, "medication_id": "m-lisinopril"}, backend, settings, NOW)
    assert result == {"status": "not_found", "reason_code": "medication_not_found"}


def test_settings_from_config_without_optional_features():
    config = {"verification": {"primary_factors": ["family_name", "birth_date"]},
              "medication_requests": None, "diagnostic_reports": None, "communication_requests": None}
    settings = ops.Settings.from_config(config)
    assert settings.medication_requests == {} and settings.diagnostic_reports == {} and settings.communication_requests == {}
