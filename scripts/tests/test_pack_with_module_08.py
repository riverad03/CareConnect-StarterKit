"""The CareConnect Health scenario pack works with module 08 (step 1 and step 2 data, unit level).

Repo-level test: loads the real committed synthetic patients and the pack's
configuration (exactly what to-tfvars passes to Terraform) into a mocked
DynamoDB table and checks the story outcomes the demo script relies on.
Module code stays unaware of the pack; only this test joins them.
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

PACK = REPO_ROOT / "journey" / "careconnect-health"
ORG = load_yaml(PACK / "organization.yaml")
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)


def persona():
    bundle = json.loads((PACK / "data" / "fhir" / f"{ORG['persona']['patient_id']}.json").read_text())
    return bundle["entry"][0]["resource"]


@pytest.fixture
def store(monkeypatch, tmp_path):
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
        config["session_ttl_minutes"] = 60
        settings = operations.Settings.from_config(config)
        backend = DynamoDbBackend("t", client)
        counts = loader.load(backend, sorted((PACK / "data" / "fhir").glob("*.json")), settings)
        assert counts["patients"] == 20
        yield backend, settings


def test_step1_persona_needs_disambiguation_then_matches(store):
    backend, settings = store
    p = persona()
    factors = {"family_name": p["name"][0]["family"], "birth_date": p["birthDate"]}
    first = operations.verify_patient(factors, backend, settings, NOW)
    assert first["status"] == "multiple_matches" and first["needs_disambiguation"] is True
    second = operations.verify_patient({**factors, "postal_code": p["address"][0]["postalCode"]}, backend, settings, NOW)
    assert second["status"] == "matched"
    context = operations.get_patient_context({"patient_ref": second["patient_ref"]}, backend, settings, NOW)
    assert context["first_name"] == ORG["persona"]["given"][0]
    assert context["active_medication_count"] == 3


def test_step2_persona_refill_is_eligible(store):
    backend, settings = store
    p = persona()
    ref = operations.verify_patient(
        {"family_name": p["name"][0]["family"], "birth_date": p["birthDate"], "postal_code": p["address"][0]["postalCode"]},
        backend, settings, NOW,
    )["patient_ref"]
    meds = operations.list_active_medications({"patient_ref": ref}, backend, settings, NOW)["medications"]
    ready = operations.prepare_medication_request({"patient_ref": ref, "medication_id": meds[0]["medication_id"]}, backend, settings, NOW)
    assert ready["status"] == "ready"
    assert ready["summary"].startswith("Request a refill of ")
    slots = operations.list_available_slots({"patient_ref": ref, "service_id": "primary_care"}, backend, settings, NOW)
    assert slots["status"] == "ok" and slots["slots"]
