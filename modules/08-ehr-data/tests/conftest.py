"""Shared fixtures for module 08 tests.

Everything here is self-contained: the tests build their own small synthetic
FHIR bundles and never read the scenario pack, so they pass in a copy of this
folder outside the repo (copy-out, eval E2).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from ehr import fhir, loader
from ehr.backends.dynamodb import DynamoDbBackend
from ehr.backends.fhir import FhirBackend
from ehr.fhir_client import FhirClient
from ehr.operations import Settings
from fhir_double import BASE_URL, FhirDouble

TABLE = "careconnect-test-08-ehr"
# Tuesday 27 October 2026, 10:00 in America/New_York.
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)

CONFIG = {
    "verification": {"primary_factors": ["family_name", "birth_date"], "disambiguation_factors": ["postal_code"], "max_attempts": 2},
    "medication_requests": {
        "label": "Renewal",
        "eligibility": {"max_days_since_authored": 365, "excluded_terms": ["oxycodone"]},
        "reason_codes": {},
        "summary_template": "Renew {medication} for {first_name}",
    },
    "appointments": {
        "timezone": "America/New_York",
        "booking_horizon_days": 14,
        "min_notice_hours": 24,
        "services": [
            {"id": "visit", "label": "Clinic visit", "duration_minutes": 30,
             "hours": {"mon": ["09:00-12:00"], "tue": ["09:00-12:00"], "wed": ["09:00-10:00"], "thu": ["09:00-12:00"], "fri": ["09:00-12:00"]}},
        ],
        "summary_template": "Book a {service} on {start_local} for {first_name}",
    },
    "confirmation": {"ttl_minutes": 10},
    "session_ttl_minutes": 60,
    # Fictional plans and payers for tests only.
    "prior_authorization": {
        "plans": [{"id": "plan_a", "label": "Test Plan A"}, {"id": "plan_b", "label": "Test Plan B"},
                  {"id": "none", "label": "No coverage"}],
        "payer_map": {"Example Payer One": "plan_a", "NO_COVERAGE": "none"},
        "default_plan": "plan_b",
        "facts": [{"id": "fact_one", "condition_codes": ["1001", "1002"]}, {"id": "fact_two", "condition_codes": ["2001"]}],
        "procedures": [{"id": "scan", "label": "a test scan"}, {"id": "therapy", "label": "test therapy"}],
        "case": {"offer_for": ["required", "more_information_needed"], "label": "Test case (stand-in)",
                 "summary": "Someone will follow up about {procedure}. Open it?"},
    },
}

# Coverage (payer display) and Condition codes per synthetic person. p-003 has no coverage.
COVERAGE = {"p-001": "Example Payer One", "p-002": "Example Payer Unmapped"}
CONDITIONS = {
    "p-001": [("c-1", "1002", "Test condition one", "confirmed"), ("c-2", "2001", "Test condition two", "refuted")],
}

# Synthetic people for tests only.
PEOPLE = {
    "p-001": {"family": "Testerson", "given": "Alex", "birth": "1970-05-06", "postal": "01906", "phone": "555-010-0001"},
    # Same name and birth date as p-001, different postal code: the "multiple matches" path.
    "p-002": {"family": "Testerson", "given": "Alex", "birth": "1970-05-06", "postal": "01702", "phone": "555-010-0002"},
    "p-003": {"family": "Müller-O'Dwyer", "given": "Renée", "birth": "1985-12-01", "postal": "02139", "phone": "555-010-0003"},
}

MEDS = {
    "p-001": [
        ("m-lisinopril", "active", "2026-10-12", "lisinopril 10 MG Oral Tablet"),
        ("m-old", "active", "2024-01-15", "metformin 500 MG Oral Tablet"),
        ("m-oxy", "active", "2026-10-01", "oxycodone 5 MG Oral Tablet"),
        ("m-stopped", "stopped", "2026-09-01", "naproxen 220 MG Oral Tablet"),
    ],
}


def tag(resource: dict) -> dict:
    resource["meta"] = {"tag": [dict(fhir.HTEST_TAG)]}
    return resource


def make_bundle(pid: str) -> dict:
    p = PEOPLE[pid]
    patient = tag({
        "resourceType": "Patient", "id": pid,
        "name": [{"use": "official", "family": p["family"], "given": [p["given"]]}],
        "birthDate": p["birth"],
        "address": [{"postalCode": p["postal"]}],
        "telecom": [{"system": "phone", "value": p["phone"]}],
        "communication": [{"language": {"coding": [{"code": "en-US"}]}}],
    })
    entries = [patient]
    for mid, status, authored, text in MEDS.get(pid, []):
        entries.append(tag({
            "resourceType": "MedicationRequest", "id": mid, "status": status, "intent": "order",
            "authoredOn": f"{authored}T10:00:00-04:00", "medicationCodeableConcept": {"text": text},
            "subject": {"reference": f"Patient/{pid}"},
        }))
    if pid in COVERAGE:
        entries.append(tag({
            "resourceType": "Coverage", "id": f"cov-{pid}", "status": "active",
            "payor": [{"display": COVERAGE[pid]}], "type": {"text": COVERAGE[pid]},
            "beneficiary": {"reference": f"Patient/{pid}"},
        }))
    for cid, code, text, verification in CONDITIONS.get(pid, []):
        entries.append(tag({
            "resourceType": "Condition", "id": cid,
            "verificationStatus": {"coding": [{"code": verification}]},
            "code": {"coding": [{"system": "http://snomed.info/sct", "code": code, "display": text}], "text": text},
            "subject": {"reference": f"Patient/{pid}"},
        }))
    return {"resourceType": "Bundle", "type": "transaction", "entry": [
        {"resource": r, "request": {"method": "PUT", "url": f"{r['resourceType']}/{r['id']}"}} for r in entries
    ]}


def sensitive_tokens() -> list[str]:
    tokens = []
    for p in PEOPLE.values():
        tokens += [p["family"], p["given"], p["birth"], p["postal"], p["phone"]]
    for meds in MEDS.values():
        tokens += [m[3] for m in meds]
    tokens += list(COVERAGE.values())
    for conditions in CONDITIONS.values():
        tokens += [c[1] for c in conditions] + [c[2] for c in conditions]
    return tokens


@pytest.fixture
def aws_env(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName=TABLE, BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}],
        )
        yield client


@pytest.fixture
def settings() -> Settings:
    return Settings.from_config(json.loads(json.dumps(CONFIG)))


@pytest.fixture
def bundles_dir(tmp_path) -> Path:
    folder = tmp_path / "bundles"
    folder.mkdir()
    for pid in PEOPLE:
        (folder / f"{pid}.json").write_text(json.dumps(make_bundle(pid)), encoding="utf-8")
    return folder


@pytest.fixture
def fhir_server() -> FhirDouble:
    return FhirDouble()


@pytest.fixture(params=["dynamodb", "fhir"])
def backend(request, aws_env, settings, bundles_dir, fhir_server):
    """Every operation test runs against the DynamoDB backend and a FHIR store (in-memory double)."""
    store = DynamoDbBackend(TABLE, aws_env)
    if request.param == "fhir":
        store = FhirBackend(store, FhirClient(BASE_URL, fhir_server))
    loader.load(store, sorted(bundles_dir.glob("*.json")), settings)
    return store


@pytest.fixture
def lambda_env(monkeypatch):
    monkeypatch.setenv("EHR_TABLE", TABLE)
    monkeypatch.setenv("EHR_CONFIG", json.dumps(CONFIG))
    os.environ.pop("CARECONNECT_SANDBOX", None)
