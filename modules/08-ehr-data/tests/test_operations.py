"""Operation behavior against a mocked DynamoDB table (requirements 1.5, 2, 9)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import NOW
from ehr import operations as ops

ALEX = {"family_name": "Testerson", "birth_date": "1970-05-06"}


def verify(backend, settings, **factors):
    return ops.verify_patient(factors, backend, settings, NOW)


def ref_for_alex(backend, settings):
    result = verify(backend, settings, **ALEX, postal_code="01906")
    assert result["status"] == "matched"
    return result["patient_ref"]


# ------------------------------------------------------------------ verification (Requirement 2)

def test_primary_factors_alone_match_two_records(backend, settings):  # 2.1, 2.6
    result = verify(backend, settings, **ALEX)
    assert result == {"status": "multiple_matches", "reason_code": "multiple_matches", "needs_disambiguation": True}


def test_disambiguation_narrows_to_one(backend, settings):  # 2.2, 2.6
    result = verify(backend, settings, **ALEX, postal_code="01906")
    assert result["status"] == "matched"
    assert result["patient_ref"].startswith("pr_") and len(result["patient_ref"]) == 35
    assert "p-001" not in result["patient_ref"]  # the FHIR ID never leaves the module


def test_wrong_disambiguation_is_not_found(backend, settings):  # 2.2, 2.3
    assert verify(backend, settings, **ALEX, postal_code="99999")["status"] == "not_found"


def test_multiple_matches_after_all_factors_cannot_narrow(backend, settings, monkeypatch):
    settings.verification["disambiguation_factors"] = []
    result = verify(backend, settings, **ALEX)
    assert result["status"] == "multiple_matches"
    assert result["needs_disambiguation"] is False


@pytest.mark.parametrize("family", ["müller-o'dwyer", "MULLER ODWYER", "  Muller-ODwyer "])
def test_names_ignore_case_accents_punctuation(backend, settings, family):  # 2.4
    assert verify(backend, settings, family_name=family, birth_date="1985-12-01")["status"] == "matched"


@pytest.mark.parametrize("factors, reason", [
    ({"family_name": "Testerson"}, "missing_factors"),
    ({"family_name": "Testerson", "birth_date": "1970-02-30"}, "missing_factors"),
    ({"family_name": "Nobody", "birth_date": "1970-05-06"}, "not_found"),
])
def test_not_found_returns_no_patient_data(backend, settings, factors, reason):  # 2.3
    result = verify(backend, settings, **factors)
    assert result == {"status": "not_found", "reason_code": reason, "needs_disambiguation": False}


def test_factor_choice_comes_from_settings(backend, settings, aws_env, bundles_dir):  # 2.5
    from ehr import loader
    settings.verification["primary_factors"] = ["family_name", "postal_code"]
    loader.load(backend, sorted(bundles_dir.glob("*.json")), settings)
    assert verify(backend, settings, family_name="Testerson", postal_code="01702")["status"] == "matched"
    # The old lookup (family name + birth date) was removed on reload.
    settings.verification["primary_factors"] = ["family_name", "birth_date"]
    assert verify(backend, settings, **ALEX)["status"] == "not_found"


def with_voice_profile(backend, settings, bundles_dir):
    """Add a profile that verifies by keyed-in numbers, and reload so its lookups exist."""
    from ehr import loader
    settings.verification_profiles["keyed"] = {"primary_factors": ["birth_date", "postal_code"], "disambiguation_factors": []}
    loader.load(backend, sorted(bundles_dir.glob("*.json")), settings)


def test_profile_verifies_with_its_own_factors(backend, settings, bundles_dir):  # module 01 requirement 9 (voice)
    with_voice_profile(backend, settings, bundles_dir)
    result = verify(backend, settings, birth_date="1970-05-06", postal_code="01906", profile="keyed")
    assert result["status"] == "matched" and result["patient_ref"].startswith("pr_")
    # The default verification is unchanged next to it.
    assert verify(backend, settings, **ALEX, postal_code="01906")["status"] == "matched"


def test_profile_ignores_factors_it_doesnt_use(backend, settings, bundles_dir):
    with_voice_profile(backend, settings, bundles_dir)
    assert verify(backend, settings, birth_date="1970-05-06", postal_code="99999", profile="keyed")["status"] == "not_found"
    # A family name alone doesn't help the keyed profile.
    result = verify(backend, settings, family_name="Testerson", birth_date="1970-05-06", profile="keyed")
    assert result["reason_code"] == "missing_factors"


def test_unknown_profile_is_refused(backend, settings):
    from careconnect_lib.contracts import InvalidInput
    with pytest.raises(InvalidInput):
        verify(backend, settings, birth_date="1970-05-06", postal_code="01906", profile="nope")


def test_removing_a_profile_leaves_the_default_working(backend, settings, bundles_dir):
    from ehr import loader
    with_voice_profile(backend, settings, bundles_dir)
    settings.verification_profiles.clear()
    loader.load(backend, sorted(bundles_dir.glob("*.json")), settings)
    assert verify(backend, settings, **ALEX, postal_code="01906")["status"] == "matched"


def test_profile_without_primary_factors_is_a_configuration_error():
    with pytest.raises(ValueError):
        ops.Settings.from_config({"verification": {"primary_factors": ["family_name"]},
                                  "verification_profiles": {"bad": {"primary_factors": []}}})


# ------------------------------------------------------------------ sessions (Requirement 1.5)

def test_reads_need_a_live_session(backend, settings):  # 1.5
    fake = "pr_" + "x" * 32
    assert ops.get_patient_context({"patient_ref": fake}, backend, settings, NOW)["status"] == "not_found"
    ref = ref_for_alex(backend, settings)
    later = NOW + timedelta(minutes=61)
    assert ops.list_active_medications({"patient_ref": ref}, backend, settings, later)["reason_code"] == "session_not_found"


def test_patient_context_is_minimal(backend, settings):
    ref = ref_for_alex(backend, settings)
    context = ops.get_patient_context({"patient_ref": ref}, backend, settings, NOW)
    assert context == {"status": "ok", "first_name": "Alex", "preferred_language": "en-US",
                       "active_medication_count": 3, "upcoming_appointment_count": 0}


def test_active_medications_only(backend, settings):
    ref = ref_for_alex(backend, settings)
    meds = ops.list_active_medications({"patient_ref": ref}, backend, settings, NOW)["medications"]
    assert [m["medication_id"] for m in meds] == ["m-lisinopril", "m-old", "m-oxy"]
    assert meds[0] == {"medication_id": "m-lisinopril", "display": "lisinopril 10 MG Oral Tablet", "authored_on": "2026-10-12"}


# ------------------------------------------------------------------ medication requests (Requirement 9)

def prepare_med(backend, settings, ref, medication_id, now=NOW):
    return ops.prepare_medication_request({"patient_ref": ref, "medication_id": medication_id}, backend, settings, now)


def confirm(backend, settings, ref, confirmation_id, yes=True, now=NOW):
    return ops.confirm_change({"patient_ref": ref, "confirmation_id": confirmation_id, "patient_confirmed": yes}, backend, settings, now)


def test_prepare_does_not_change_records(backend, settings):  # 9.1
    ref = ref_for_alex(backend, settings)
    before = backend.list_resources("p-001", "MedicationRequest")
    result = prepare_med(backend, settings, ref, "m-lisinopril")
    assert result["status"] == "ready"
    assert result["summary"] == "Renew lisinopril 10 MG Oral Tablet for Alex"
    assert result["confirmation_id"].startswith("cf_")
    assert result["expires_at"] == "2026-10-27T14:10:00Z"
    assert backend.list_resources("p-001", "MedicationRequest") == before


@pytest.mark.parametrize("medication_id, reason", [
    ("m-old", "too_old"), ("m-oxy", "needs_clinician"), ("m-stopped", "not_active"),
])
def test_eligibility_rules(backend, settings, medication_id, reason):  # 9.1
    ref = ref_for_alex(backend, settings)
    assert prepare_med(backend, settings, ref, medication_id) == {"status": "not_eligible", "reason_code": reason}


def test_unknown_or_other_patients_medication(backend, settings):
    ref = ref_for_alex(backend, settings)
    assert prepare_med(backend, settings, ref, "m-nope")["reason_code"] == "medication_not_found"


def test_confirm_applies_once(backend, settings):  # 9.3, 9.5, 9.6
    ref = ref_for_alex(backend, settings)
    cid = prepare_med(backend, settings, ref, "m-lisinopril")["confirmation_id"]
    applied = confirm(backend, settings, ref, cid)
    assert applied["status"] == "applied"
    created = backend.get_resource("p-001", "MedicationRequest", applied["record_id"])
    assert created["status"] == "draft"
    assert created["basedOn"] == [{"reference": "MedicationRequest/m-lisinopril"}]
    assert created["meta"]["tag"][0]["code"] == "HTEST"
    assert confirm(backend, settings, ref, cid) == {"status": "rejected", "reason_code": "invalid_confirmation"}
    # A second request for the same medication is blocked while one is pending.
    assert prepare_med(backend, settings, ref, "m-lisinopril")["reason_code"] == "already_requested"


def test_two_confirmations_for_same_medication(backend, settings):  # race: only one applies
    ref = ref_for_alex(backend, settings)
    first = prepare_med(backend, settings, ref, "m-lisinopril")["confirmation_id"]
    second = prepare_med(backend, settings, ref, "m-lisinopril")["confirmation_id"]
    assert confirm(backend, settings, ref, first)["status"] == "applied"
    assert confirm(backend, settings, ref, second) == {"status": "rejected", "reason_code": "already_requested"}


def test_confirm_requires_explicit_yes(backend, settings):  # 9.4
    ref = ref_for_alex(backend, settings)
    cid = prepare_med(backend, settings, ref, "m-lisinopril")["confirmation_id"]
    assert confirm(backend, settings, ref, cid, yes=False) == {"status": "rejected", "reason_code": "not_confirmed"}
    assert confirm(backend, settings, ref, cid)["status"] == "applied"  # still usable after a "no"


def test_confirm_rejects_other_patient(backend, settings):  # 9.4
    alex = ref_for_alex(backend, settings)
    renee = verify(backend, settings, family_name="Müller-O'Dwyer", birth_date="1985-12-01")["patient_ref"]
    cid = prepare_med(backend, settings, alex, "m-lisinopril")["confirmation_id"]
    assert confirm(backend, settings, renee, cid) == {"status": "rejected", "reason_code": "invalid_confirmation"}


def test_confirmation_expires(backend, settings):  # 9.5
    ref = ref_for_alex(backend, settings)
    cid = prepare_med(backend, settings, ref, "m-lisinopril")["confirmation_id"]
    assert confirm(backend, settings, ref, cid, now=NOW + timedelta(minutes=11))["reason_code"] == "invalid_confirmation"


def test_unknown_confirmation(backend, settings):
    ref = ref_for_alex(backend, settings)
    assert confirm(backend, settings, ref, "cf_" + "q" * 32)["reason_code"] == "invalid_confirmation"


# ------------------------------------------------------------------ appointments (Requirement 9)

def slots_for(backend, settings, ref, now=NOW):
    return ops.list_available_slots({"patient_ref": ref, "service_id": "visit"}, backend, settings, now)


def test_slots_respect_notice_and_hours(backend, settings):  # 9.7
    ref = ref_for_alex(backend, settings)
    result = slots_for(backend, settings, ref)
    assert result["service_label"] == "Clinic visit"
    first = result["slots"][0]
    # 24 hours' notice from Tue 10:00 local: Wed 10:00 is the end of Wednesday's hours, so Thursday 09:00 is first.
    assert first["start_local"] == "2026-10-29T09:00:00-04:00"
    assert first["display"] == "Thursday, October 29, 9:00 AM"
    assert len(result["slots"]) == 10


def test_unknown_service(backend, settings):
    ref = ref_for_alex(backend, settings)
    result = ops.list_available_slots({"patient_ref": ref, "service_id": "nope"}, backend, settings, NOW)
    assert result == {"status": "not_found", "reason_code": "unknown_service"}


def test_book_and_slot_disappears(backend, settings):  # 9.2, 9.3, 9.7
    ref = ref_for_alex(backend, settings)
    slot = slots_for(backend, settings, ref)["slots"][0]
    ready = ops.prepare_appointment({"patient_ref": ref, "slot_id": slot["slot_id"]}, backend, settings, NOW)
    assert ready["summary"] == "Book a Clinic visit on Thursday, October 29, 9:00 AM for Alex"
    applied = confirm(backend, settings, ref, ready["confirmation_id"])
    assert applied["status"] == "applied"
    appointment = backend.get_resource("p-001", "Appointment", applied["record_id"])
    assert appointment["start"] == "2026-10-29T13:00:00Z" and appointment["end"] == "2026-10-29T13:30:00Z"
    assert slot["slot_id"] not in [s["slot_id"] for s in slots_for(backend, settings, ref)["slots"]]
    context = ops.get_patient_context({"patient_ref": ref}, backend, settings, NOW)
    assert context["upcoming_appointment_count"] == 1


def test_slot_taken_between_prepare_and_confirm(backend, settings):  # 9.4
    alex = ref_for_alex(backend, settings)
    renee = verify(backend, settings, family_name="Muller ODwyer", birth_date="1985-12-01")["patient_ref"]
    slot_id = slots_for(backend, settings, alex)["slots"][0]["slot_id"]
    a = ops.prepare_appointment({"patient_ref": alex, "slot_id": slot_id}, backend, settings, NOW)
    r = ops.prepare_appointment({"patient_ref": renee, "slot_id": slot_id}, backend, settings, NOW)
    assert confirm(backend, settings, renee, r["confirmation_id"])["status"] == "applied"
    assert confirm(backend, settings, alex, a["confirmation_id"]) == {"status": "rejected", "reason_code": "slot_taken"}
    again = ops.prepare_appointment({"patient_ref": alex, "slot_id": slot_id}, backend, settings, NOW)
    assert again == {"status": "not_eligible", "reason_code": "slot_taken"}


@pytest.mark.parametrize("slot_id", [
    "visit|2026-10-27T14:00:00Z",   # inside notice period
    "visit|2026-10-29T13:10:00Z",   # not on the schedule grid
    "visit|2026-11-30T14:00:00Z",   # beyond the horizon
])
def test_prepare_rejects_slots_not_offered(backend, settings, slot_id):  # 9.2
    ref = ref_for_alex(backend, settings)
    result = ops.prepare_appointment({"patient_ref": ref, "slot_id": slot_id}, backend, settings, NOW)
    assert result == {"status": "not_eligible", "reason_code": "slot_unavailable"}


def test_operation_names_are_use_case_neutral():  # 9.8
    names = set(ops.READ_OPERATIONS) | set(ops.WRITE_OPERATIONS)
    assert not any(word in name for name in names for word in ("refill", "prescription", "prior_auth", "callback"))
    # Whole words only: "available" contains "lab".
    assert not any(word in name.split("_") for name in names for word in ("lab", "labs"))
