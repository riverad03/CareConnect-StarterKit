"""get_coverage_facts_v2: unknown is never false (module 04, evidence investigation).
facts_v2 is a pure function over a patient's Conditions, so every status is tested
without a backend. A few tests go through the real operation and the contract.
"""
from __future__ import annotations
import json
import pytest
from conftest import CONFIG, NOW, sensitive_tokens
from ehr import handler
from ehr import operations as ops
from test_coverage_and_cases import ref
FACTS = [{"id": "fact_one", "condition_codes": ["1001", "1002"]}, {"id": "fact_two", "condition_codes": ["2001"]}]
def condition(code, verification="confirmed", recorded=None, onset=None):
    c = {"resourceType": "Condition", "code": {"coding": [{"code": code, "display": "Test condition"}]}}
    if verification is not None:
        c["verificationStatus"] = {"coding": [{"code": verification}]}
    if recorded:
        c["recordedDate"] = recorded
    if onset:
        c["onsetDateTime"] = onset
    return c
def status(conditions, fact_id="fact_one"):
    return next(f for f in ops.facts_v2(conditions, FACTS) if f["id"] == fact_id)
# ------------------------------------------------------------------ the four statuses
def test_no_conditions_is_unknown_not_false():
    assert status([]) == {"id": "fact_one", "status": "unknown", "source": "none", "as_of": None}
def test_unrelated_condition_is_unknown():
    assert status([condition("9999")])["status"] == "unknown"
def test_confirmed_match_is_true_with_its_date():
    assert status([condition("1002", recorded="2025-11-02T10:00:00-05:00")]) == {
        "id": "fact_one", "status": "true", "source": "structured", "as_of": "2025-11-02"}
def test_no_verification_status_counts_as_true_like_v1():
    assert status([condition("1001", verification=None)])["status"] == "true"
def test_refuted_match_is_false():
    assert status([condition("1002", "refuted", recorded="2025-12-01")]) == {
        "id": "fact_one", "status": "false", "source": "structured", "as_of": "2025-12-01"}
def test_confirmed_and_refuted_conflict_and_use_the_newest_date():
    result = status([condition("1001", recorded="2025-01-05"), condition("1002", "refuted", recorded="2025-12-01")])
    assert result["status"] == "conflicting" and result["as_of"] == "2025-12-01"
@pytest.mark.parametrize("verification", ["unconfirmed", "provisional", "differential", "entered-in-error"])
def test_uncertain_or_erroneous_records_are_unknown_not_true_and_not_false(verification):
    assert status([condition("1002", verification)])["status"] == "unknown"
def test_unconfirmed_alongside_refuted_is_still_false():
    assert status([condition("1002", "provisional"), condition("1001", "refuted")])["status"] == "false"
def test_a_record_without_a_date_has_no_as_of():
    assert status([condition("1002")])["as_of"] is None
def test_onset_date_is_used_when_there_is_no_recorded_date():
    assert status([condition("1002", onset="2024-03-09T00:00:00Z")])["as_of"] == "2024-03-09"
def test_each_fact_is_judged_on_its_own_codes():
    result = ops.facts_v2([condition("1002"), condition("2001", "refuted")], FACTS)
    assert [(f["id"], f["status"]) for f in result] == [("fact_one", "true"), ("fact_two", "false")]
def test_output_has_no_codes_or_descriptions():
    text = json.dumps(ops.facts_v2([condition("1002", recorded="2025-11-02")], FACTS))
    assert "1002" not in text and "Test condition" not in text
# ------------------------------------------------------------------ the operation
def facts(backend, settings, patient_ref):
    return ops.get_coverage_facts_v2({"patient_ref": patient_ref}, backend, settings, NOW)
def test_operation_reports_true_false_and_matches_the_contract(backend, settings):
    # p-001 has fact_one confirmed and fact_two refuted (conftest).
    result = facts(backend, settings, ref(backend, settings, "01906"))
    assert result["status"] == "ok" and result["plan_id"] == "plan_a"
    assert [(f["id"], f["status"]) for f in result["facts"]] == [("fact_one", "true"), ("fact_two", "false")]
    handler.validate(handler.schema("get_coverage_facts_v2", "output"), result)
def test_patient_without_conditions_is_unknown_for_every_fact(backend, settings):
    result = facts(backend, settings, ref(backend, settings, "01702"))
    assert {f["status"] for f in result["facts"]} == {"unknown"}
    # v1 reports the same patient as "present: False" for both: the difference this operation exists for.
    v1 = ops.get_coverage_summary({"patient_ref": ref(backend, settings, "01702")}, backend, settings, NOW)
    assert {f["present"] for f in v1["facts"]} == {False}
def test_operation_needs_a_session(backend, settings):
    assert facts(backend, settings, "pr_" + "x" * 32) == {"status": "not_found", "reason_code": "session_not_found"}
def test_operation_not_configured(backend, settings):
    settings.prior_authorization = {}
    assert facts(backend, settings, ref(backend, settings, "01906")) == {"status": "not_found", "reason_code": "coverage_not_configured"}
def test_operation_output_has_no_payer_names_or_codes(backend, settings):
    text = json.dumps(facts(backend, settings, ref(backend, settings, "01906")))
    for token in sensitive_tokens():
        assert token not in text
def test_operation_is_direct_only():
    assert "get_coverage_facts_v2" in ops.READ_OPERATIONS
    assert "get_coverage_facts_v2" in ops.DIRECT_ONLY_OPERATIONS
def test_https_entry_point_refuses_it(monkeypatch):
    """Through the real read entry point: a valid shared key still can't reach a direct-only operation."""
    from test_handler import KEY, http_event
    monkeypatch.setattr(handler, "_expected_api_key", lambda: KEY)
    event = http_event({"operation": "get_coverage_facts_v2", "input": {"patient_ref": "pr_" + "x" * 32}})
    response = handler.read_handler(event)
    assert response["statusCode"] == 400
    assert "pr_" not in response["body"]
# ------------------------------------------------------------------ subject_key
def test_subject_key_is_opaque_and_stable_across_sessions(backend, settings):
    first = facts(backend, settings, ref(backend, settings, "01906"))
    second = facts(backend, settings, ref(backend, settings, "01906"))     # a new session, a new patient_ref
    assert first["subject_key"] == second["subject_key"]
    assert first["subject_key"].startswith("sk_") and len(first["subject_key"]) == 35
    handler.validate(handler.schema("get_coverage_facts_v2", "output"), first)
def test_subject_key_differs_per_patient_and_hides_the_record_id(backend, settings):
    alex = facts(backend, settings, ref(backend, settings, "01906"))
    other = facts(backend, settings, ref(backend, settings, "01702"))
    assert alex["subject_key"] != other["subject_key"]
    assert "p-001" not in json.dumps(alex) and "p-002" not in json.dumps(other)
def test_subject_key_is_a_one_way_hash_of_the_patient_id():
    assert ops.subject_key("p-001") == ops.subject_key("p-001")
    assert ops.subject_key("p-001") != ops.subject_key("p-002")
    assert "p-001" not in ops.subject_key("p-001")
def test_not_found_has_no_subject_key(backend, settings):
    assert "subject_key" not in facts(backend, settings, "pr_" + "x" * 32)
# ------------------------------------------------------------------ get_coverage_facts_for_subject (module 04's recheck)
def for_subject(backend, settings, key):
    return ops.get_coverage_facts_for_subject({"subject_key": key}, backend, settings, NOW)
def test_a_key_from_an_earlier_session_gives_the_same_facts_after_the_session_is_gone(backend, settings):
    first = facts(backend, settings, ref(backend, settings, "01906"))
    later = for_subject(backend, settings, first["subject_key"])
    assert later == first
    handler.validate(handler.schema("get_coverage_facts_for_subject", "output"), later)
def test_a_key_nobody_was_given_finds_nothing(backend, settings):
    key = ops.subject_key("p-001")                    # a valid-looking key that was never returned by a session
    assert for_subject(backend, settings, key) == {"status": "not_found", "reason_code": "subject_not_found"}
def test_a_changed_record_is_seen_by_the_lookup(backend, settings):
    key = facts(backend, settings, ref(backend, settings, "01702"))["subject_key"]
    assert {f["status"] for f in for_subject(backend, settings, key)["facts"]} == {"unknown"}
def test_lookup_not_configured(backend, settings):
    key = facts(backend, settings, ref(backend, settings, "01906"))["subject_key"]
    settings.prior_authorization = {}
    assert for_subject(backend, settings, key) == {"status": "not_found", "reason_code": "coverage_not_configured"}
def test_lookup_output_has_no_record_id_or_codes(backend, settings):
    key = facts(backend, settings, ref(backend, settings, "01906"))["subject_key"]
    text = json.dumps(for_subject(backend, settings, key))
    assert "p-001" not in text
    for token in sensitive_tokens():
        assert token not in text
def test_lookup_is_direct_only(monkeypatch):
    assert "get_coverage_facts_for_subject" in ops.READ_OPERATIONS and "get_coverage_facts_for_subject" in ops.DIRECT_ONLY_OPERATIONS
    from test_handler import KEY, http_event
    monkeypatch.setattr(handler, "_expected_api_key", lambda: KEY)
    response = handler.read_handler(http_event({"operation": "get_coverage_facts_for_subject", "input": {"subject_key": ops.subject_key("p-001")}}))
    assert response["statusCode"] == 400
