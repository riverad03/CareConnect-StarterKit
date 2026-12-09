"""The CareConnect Labs scenario pack works with module 08 (step 1 and step 2 data, unit level).

Repo-level test, like test_pack_with_module_08.py for careconnect-health: loads
the pack's committed synthetic patients and its configuration (exactly what
to-tfvars passes to Terraform) into a mocked DynamoDB table and checks the
story outcomes the labs demo script and evals rely on. Module code stays
unaware of the pack; only this test joins them.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from _common import REPO_ROOT, load_yaml

MODULE = REPO_ROOT / "modules" / "08-ehr-data"
sys.path[:0] = [str(MODULE / "src"), str(MODULE / "lib")]

from ehr import loader, operations  # noqa: E402
from ehr.backends.dynamodb import DynamoDbBackend  # noqa: E402

import params  # noqa: E402

PACK = REPO_ROOT / "journey" / "careconnect-labs"
ORG = load_yaml(PACK / "organization.yaml")
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
TOPIC = load_yaml(PACK / "steps" / "2-self-service.yaml")["communication_requests"]["topics"][0]["id"]


def patient_record(family: str = "", patient_id: str = "") -> dict:
    for path in sorted((PACK / "data" / "fhir").glob("*.json")):
        patient = json.loads(path.read_text())["entry"][0]["resource"]
        if patient["id"] == patient_id or (family and patient["name"][0]["family"] == family):
            return patient
    raise KeyError(family or patient_id)


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName="t", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}],
        )
        manifest = load_yaml(MODULE / "module.yaml")
        config = params.scenario_values(manifest, PACK)
        assert "medication_requests" not in config            # optional input the labs pack leaves out
        config["session_ttl_minutes"] = 60
        settings = operations.Settings.from_config(config)
        backend = DynamoDbBackend("t", client)
        counts = loader.load(backend, sorted((PACK / "data" / "fhir").glob("*.json")), settings)
        assert counts["patients"] == 20
        yield backend, settings


def verify(store, patient: dict) -> str:
    backend, settings = store
    factors = {"family_name": patient["name"][0]["family"], "birth_date": patient["birthDate"],
               "postal_code": patient["address"][0]["postalCode"]}
    result = operations.verify_patient(factors, backend, settings, NOW)
    assert result["status"] == "matched"
    return result["patient_ref"]


def reports(store, ref: str) -> dict:
    backend, settings = store
    return operations.list_diagnostic_reports({"patient_ref": ref}, backend, settings, NOW)


def test_persona_verifies_and_sees_one_reviewed_and_one_unreviewed_result(store):
    backend, settings = store
    p = patient_record(patient_id=ORG["persona"]["patient_id"])
    first = operations.verify_patient({"family_name": p["name"][0]["family"], "birth_date": p["birthDate"]}, backend, settings, NOW)
    assert first["status"] == "multiple_matches" and first["needs_disambiguation"] is True
    result = reports(store, verify(store, p))
    assert result["status"] == "ok"
    listed = result["reports"]
    assert all(set(r) == {"report_id", "display", "ready", "date", "reviewed"} for r in listed)
    assert [(r["ready"], r["date"], r["reviewed"]) for r in listed] == [(True, "2026-10-12", False), (True, "2022-09-19", True)]


def test_pending_result_shows_not_ready_without_date_or_review(store):
    listed = reports(store, verify(store, patient_record("Berge")))["reports"]
    assert listed and all(r["ready"] is False and set(r) == {"report_id", "display", "ready"} for r in listed)


def test_patient_without_lab_reports_gets_an_empty_list(store):
    assert reports(store, verify(store, patient_record("Murphy"))) == {"status": "ok", "reports": []}


def test_callback_request_is_confirmed_once(store):
    backend, settings = store
    ref = verify(store, patient_record("Johns"))
    ready = operations.prepare_communication_request({"patient_ref": ref, "topic_id": TOPIC}, backend, settings, NOW)
    assert ready["status"] == "ready" and ready["summary"]
    declined = operations.confirm_change({"patient_ref": ref, "confirmation_id": ready["confirmation_id"], "patient_confirmed": False},
                                         backend, settings, NOW)
    assert declined == {"status": "rejected", "reason_code": "not_confirmed"}
    applied = operations.confirm_change({"patient_ref": ref, "confirmation_id": ready["confirmation_id"], "patient_confirmed": True},
                                        backend, settings, NOW)
    assert applied["status"] == "applied"
    patient_id = patient_record("Johns")["id"]
    written = backend.list_resources(patient_id, "CommunicationRequest")
    assert len(written) == 1 and written[0]["category"][0]["coding"][0]["code"] == TOPIC
    again = operations.prepare_communication_request({"patient_ref": ref, "topic_id": TOPIC}, backend, settings, NOW)
    assert again == {"status": "not_eligible", "reason_code": "already_requested"}


def test_medication_requests_are_not_configured(store):
    backend, settings = store
    patient = patient_record("Johns")
    ref = verify(store, patient)
    medication = next((r for r in backend.list_resources(patient["id"], "MedicationRequest")), None)
    medication_id = medication["id"] if medication else "00000000-0000-4000-8000-000000000000"
    result = operations.prepare_medication_request({"patient_ref": ref, "medication_id": medication_id}, backend, settings, NOW)
    assert result == {"status": "not_found", "reason_code": "medication_not_found"}


def test_booking_still_works(store):
    backend, settings = store
    ref = verify(store, patient_record("Johns"))
    for service in ("primary_care", "lab_draw"):
        slots = operations.list_available_slots({"patient_ref": ref, "service_id": service}, backend, settings, NOW)
        assert slots["status"] == "ok" and slots["slots"]
