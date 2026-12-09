"""Module 08 serves whatever step 1-3 configuration a scenario gives it (eval E3, scenario swap).

SCENARIO_TFVARS (set by scripts/check_scenario_swap.py) names a JSON file of this
module's Terraform variables, built from a scenario pack. Without it, the tests use
tests/fixtures/scenario.tfvars.json, a deliberately non-healthcare story, so they
also run in a copy of this folder outside the repo. Never reads a scenario pack.

The EHR configuration is built the way infra/main.tf builds ehr_config, and the
enabled operations follow main.tf's read_operations and write_operations.
"""
from __future__ import annotations

import json
import os
import string
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import NOW, TABLE, tag
from ehr import handler, loader, matching
from ehr import operations as ops
from ehr.backends.dynamodb import DynamoDbBackend
from ehr.operations import Settings

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "scenario.tfvars.json"
PID = "p-scenario"
MED_ID = "m-scenario"
CONVERSATION = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
ALL_OPERATIONS = {**ops.READ_OPERATIONS, **ops.WRITE_OPERATIONS}


def scenario_tfvars() -> dict:
    path = os.environ.get("SCENARIO_TFVARS") or str(FIXTURE)
    return json.loads(Path(path).read_text(encoding="utf-8"))


TFVARS = scenario_tfvars()


def ehr_config(tf: dict) -> dict:
    """As infra/main.tf's ehr_config (null when a variable is left at its default)."""
    plans = tf.get("plans") or []
    return {
        "verification": tf["verification"],
        "verification_profiles": tf.get("verification_profiles") or {},
        "medication_requests": tf.get("medication_requests"),
        "appointments": tf["appointments"],
        "diagnostic_reports": tf.get("diagnostic_reports"),
        "communication_requests": tf.get("communication_requests"),
        "confirmation": tf.get("confirmation") or {"ttl_minutes": 10},
        "session_ttl_minutes": tf.get("session_ttl_minutes", 60),
        "prior_authorization": None if not plans else {
            "plans": plans,
            "payer_map": tf.get("payer_map") or {},
            "default_plan": tf.get("default_plan") or "",
            "facts": tf.get("facts") or [],
            "procedures": tf.get("procedures") or [],
            "case": tf.get("case"),
        },
    }


def enabled_operations(tf: dict) -> set[str]:
    """As infra/main.tf's read_operations + write_operations (the data actions Genesys Cloud gets)."""
    enabled = {"verify_patient", "get_patient_context", "list_available_slots", "prepare_appointment", "confirm_change"}
    if tf.get("medication_requests") is not None:
        enabled |= {"list_active_medications", "prepare_medication_request"}
    if tf.get("diagnostic_reports") is not None:
        enabled.add("list_diagnostic_reports")
    if tf.get("case") is not None:
        enabled.add("prepare_case")
    if tf.get("communication_requests") is not None:
        enabled.add("prepare_communication_request")
    return enabled


CONFIG = ehr_config(TFVARS)
ENABLED = enabled_operations(TFVARS)


def placeholders(template: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(template) if name is not None}


# --------------------------------------------------------------------------- synthetic fixture records

def scenario_bundle(config: dict) -> dict:
    patient = tag({
        "resourceType": "Patient", "id": PID,
        "name": [{"use": "official", "family": "Fixtureson", "given": ["Sam"]}],
        "birthDate": "1980-02-03", "address": [{"postalCode": "01906"}],
        "telecom": [{"system": "phone", "value": "555-010-0099"}],
    })
    entries = [patient, tag({
        "resourceType": "MedicationRequest", "id": MED_ID, "status": "active", "intent": "order",
        "authoredOn": (NOW - timedelta(days=10)).strftime("%Y-%m-%dT10:00:00Z"),
        "medicationCodeableConcept": {"text": "Fixture item 1"}, "subject": {"reference": f"Patient/{PID}"},
    })]
    reports = config["diagnostic_reports"] or {}
    for n, category in enumerate(reports.get("categories") or []):
        statuses = [("ready", (reports.get("ready_statuses") or [None])[0]),
                    ("pending", (reports.get("pending_statuses") or [None])[0])]
        for kind, status in statuses:
            if status is None:
                continue
            entries.append(tag({
                "resourceType": "DiagnosticReport", "id": f"r-{n}-{kind}", "status": status,
                "category": [{"coding": [{"code": category}]}], "code": {"text": f"Fixture report {n} {kind}"},
                "issued": (NOW - timedelta(days=n + 1)).strftime("%Y-%m-%dT09:00:00Z"),
                "subject": {"reference": f"Patient/{PID}"},
            }))
    return {"resourceType": "Bundle", "type": "transaction", "entry": [
        {"resource": r, "request": {"method": "PUT", "url": f"{r['resourceType']}/{r['id']}"}} for r in entries]}


@pytest.fixture
def scenario(aws_env, tmp_path):
    settings = Settings.from_config(json.loads(json.dumps(CONFIG)))
    bundle = scenario_bundle(CONFIG)
    path = tmp_path / "scenario-bundle.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    store = DynamoDbBackend(TABLE, aws_env)
    loader.load(store, [path], settings)
    return store, settings, bundle["entry"][0]["resource"]


def call(store, settings, operation: str, data: dict) -> dict:
    """Through the handler's dispatch, which validates input and output against schemas/."""
    return handler.dispatch({"operation": operation, "input": data}, ALL_OPERATIONS, store, settings, NOW)


def verify(store, settings, patient: dict, profile: str = "") -> str:
    primary, disambiguation = settings.factors(profile)
    data = {f: matching.FACTORS[f][1](patient) for f in primary + disambiguation}
    if profile:
        data["profile"] = profile
    result = call(store, settings, "verify_patient", data)
    assert result["status"] == "matched", f"profile '{profile or 'default'}': {result['reason_code']}"
    return result["patient_ref"]


# --------------------------------------------------------------------------- tests

def test_settings_accept_the_scenario():
    settings = Settings.from_config(json.loads(json.dumps(CONFIG)))
    assert settings.appointments["services"]


def test_every_verification_profile_matches(scenario):
    store, settings, patient = scenario
    for profile in settings.profile_names():
        verify(store, settings, patient, profile)


def test_summary_templates_use_only_known_placeholders():
    known = {
        "medication_requests": {"medication", "first_name"},
        "appointments": {"service", "start_local", "first_name"},
        "communication_requests": {"topic", "first_name"},
    }
    for key, names in known.items():
        if CONFIG[key]:
            assert placeholders(CONFIG[key]["summary_template"]) <= names, key
    case = (CONFIG["prior_authorization"] or {}).get("case")
    if case:
        assert placeholders(case["summary"]) <= {"procedure"}


def ready_summary(result: dict) -> str:
    assert result["status"] == "ready", result
    assert "{" not in result["summary"] and "}" not in result["summary"]
    return result["summary"]


def test_reads_return_schema_valid_output(scenario):
    store, settings, patient = scenario
    ref = verify(store, settings, patient)
    assert call(store, settings, "get_patient_context", {"patient_ref": ref})["status"] == "ok"
    if "list_active_medications" in ENABLED:
        meds = call(store, settings, "list_active_medications", {"patient_ref": ref})
        assert [m["medication_id"] for m in meds["medications"]] == [MED_ID]
    if "list_diagnostic_reports" in ENABLED:
        result = call(store, settings, "list_diagnostic_reports", {"patient_ref": ref})
        assert result["status"] == "ok"
        reports = CONFIG["diagnostic_reports"]
        per_category = int(bool(reports.get("ready_statuses"))) + int(bool(reports.get("pending_statuses")))
        assert len(result["reports"]) == min(10, per_category * len(reports["categories"]))
        assert all("date" in r for r in result["reports"] if r["ready"])
    for service in CONFIG["appointments"]["services"]:
        slots = call(store, settings, "list_available_slots", {"patient_ref": ref, "service_id": service["id"]})
        assert slots["status"] == "ok" and slots["slots"], service["id"]


def test_appointment_is_prepared_and_confirmed(scenario):
    store, settings, patient = scenario
    ref = verify(store, settings, patient)
    service = CONFIG["appointments"]["services"][0]
    slot = call(store, settings, "list_available_slots", {"patient_ref": ref, "service_id": service["id"]})["slots"][0]
    ready = call(store, settings, "prepare_appointment", {"patient_ref": ref, "slot_id": slot["slot_id"]})
    ready_summary(ready)
    applied = call(store, settings, "confirm_change",
                   {"patient_ref": ref, "confirmation_id": ready["confirmation_id"], "patient_confirmed": True})
    assert applied["status"] == "applied"


@pytest.mark.skipif("prepare_medication_request" not in ENABLED, reason="the scenario has no medication requests")
def test_medication_request_answers_within_the_contract(scenario):
    store, settings, patient = scenario
    ref = verify(store, settings, patient)
    result = call(store, settings, "prepare_medication_request", {"patient_ref": ref, "medication_id": MED_ID})
    if result["status"] == "ready":
        ready_summary(result)
    else:
        assert result["status"] == "not_eligible"


@pytest.mark.skipif("prepare_communication_request" not in ENABLED, reason="the scenario has no follow-up requests")
def test_every_request_topic_is_prepared_confirmed_and_guarded(scenario):
    store, settings, patient = scenario
    ref = verify(store, settings, patient)
    for topic in CONFIG["communication_requests"]["topics"]:
        ready = call(store, settings, "prepare_communication_request", {"patient_ref": ref, "topic_id": topic["id"]})
        ready_summary(ready)
        applied = call(store, settings, "confirm_change",
                       {"patient_ref": ref, "confirmation_id": ready["confirmation_id"], "patient_confirmed": True})
        assert applied["status"] == "applied"
        again = call(store, settings, "prepare_communication_request", {"patient_ref": ref, "topic_id": topic["id"]})
        assert again == {"status": "not_eligible", "reason_code": "already_requested"}
    assert len(store.list_resources(PID, "CommunicationRequest")) == len(CONFIG["communication_requests"]["topics"])


@pytest.mark.skipif("prepare_case" not in ENABLED, reason="the scenario has no benefits case")
def test_benefits_case_is_prepared_after_a_recorded_check(scenario):
    store, settings, patient = scenario
    ref = verify(store, settings, patient)
    summary = call(store, settings, "get_coverage_summary", {"patient_ref": ref})
    assert summary["status"] == "ok"
    pa = CONFIG["prior_authorization"]
    procedure, determination = pa["procedures"][0]["id"], pa["case"]["offer_for"][0]
    assert call(store, settings, "record_coverage_check",
                {"patient_ref": ref, "procedure_id": procedure, "determination": determination})["status"] == "recorded"
    ready = call(store, settings, "prepare_case", {"patient_ref": ref, "procedure_id": procedure,
                                                   "determination": determination, "conversation_id": CONVERSATION})
    ready_summary(ready)


def test_operations_the_scenario_leaves_out_find_nothing(scenario):
    store, settings, patient = scenario
    ref = verify(store, settings, patient)
    if "list_diagnostic_reports" not in ENABLED:
        assert call(store, settings, "list_diagnostic_reports", {"patient_ref": ref})["status"] == "not_found"
    if "prepare_communication_request" not in ENABLED:
        assert call(store, settings, "prepare_communication_request",
                    {"patient_ref": ref, "topic_id": "any_topic"})["status"] == "not_found"
    if "prepare_medication_request" not in ENABLED:
        assert call(store, settings, "prepare_medication_request",
                    {"patient_ref": ref, "medication_id": MED_ID})["status"] == "not_found"
    if not CONFIG["prior_authorization"]:
        assert call(store, settings, "get_coverage_summary", {"patient_ref": ref})["status"] == "not_found"
    if "prepare_case" not in ENABLED:
        assert call(store, settings, "prepare_case", {"patient_ref": ref, "procedure_id": "any_procedure",
                                                      "determination": "required",
                                                      "conversation_id": CONVERSATION})["status"] == "not_found"
