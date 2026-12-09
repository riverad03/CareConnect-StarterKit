"""FHIR backend specifics: outbox retry, patient scoping, namespacing on shared servers, loader targets."""

from __future__ import annotations

import json

import pytest

from conftest import NOW, TABLE, make_bundle
from ehr import loader, operations as ops
from ehr.backends.dynamodb import DynamoDbBackend
from ehr.backends.fhir import FhirBackend, belongs_to, deployment_tag
from ehr.fhir_client import FhirClient, FhirError
from fhir_double import BASE_URL, FhirDouble


@pytest.fixture
def server() -> FhirDouble:
    return FhirDouble()


def fhir_backend(aws_env, server, prefix="") -> FhirBackend:
    return FhirBackend(DynamoDbBackend(TABLE, aws_env), FhirClient(BASE_URL, server), id_prefix=prefix)


@pytest.fixture
def loaded(aws_env, server, settings, bundles_dir) -> FhirBackend:
    store = fhir_backend(aws_env, server)
    loader.load(store, sorted(bundles_dir.glob("*.json")), settings)
    return store


def alex_ref(store, settings) -> str:
    return ops.verify_patient({"family_name": "Testerson", "birth_date": "1970-05-06", "postal_code": "01906"},
                              store, settings, NOW)["patient_ref"]


def confirm(store, settings, ref, cid):
    return ops.confirm_change({"patient_ref": ref, "confirmation_id": cid, "patient_confirmed": True}, store, settings, NOW)


def test_records_go_to_fhir_and_lookups_to_dynamodb(loaded, server, aws_env):
    assert len(server.of_type("Patient")) == 3
    assert len(server.of_type("MedicationRequest")) == 4
    items = aws_env.scan(TableName=TABLE)["Items"]
    # No clinical records in the table: only verification lookups.
    assert all(not item["sk"]["S"].startswith("RES#") for item in items)
    assert all(item["sk"]["S"] in ("LOOKUPREF", "STATE") or item["sk"]["S"].startswith("PATIENT#") for item in items)


def test_failed_fhir_write_is_finished_on_retry(loaded, server, settings, aws_env):
    ref = alex_ref(loaded, settings)
    cid = ops.prepare_medication_request({"patient_ref": ref, "medication_id": "m-lisinopril"}, loaded, settings, NOW)["confirmation_id"]
    before = len(server.of_type("MedicationRequest"))
    server.fail_put = [503, 503]  # the PUT and its one retry both fail
    with pytest.raises(FhirError):
        confirm(loaded, settings, ref, cid)
    assert len(server.of_type("MedicationRequest")) == before
    assert loaded.control.get_outbox(cid, ref) is not None

    retried = confirm(loaded, settings, ref, cid)
    assert retried["status"] == "applied"
    assert len(server.of_type("MedicationRequest")) == before + 1
    assert loaded.get_resource("p-001", "MedicationRequest", retried["record_id"]) is not None
    assert loaded.control.get_outbox(cid, ref) is None
    # A third try finds nothing left to do.
    assert confirm(loaded, settings, ref, cid) == {"status": "rejected", "reason_code": "invalid_confirmation"}
    assert len(server.of_type("MedicationRequest")) == before + 1


def test_outbox_is_scoped_to_the_patient_ref(loaded, server, settings):
    alex = alex_ref(loaded, settings)
    renee = ops.verify_patient({"family_name": "Müller-O'Dwyer", "birth_date": "1985-12-01"}, loaded, settings, NOW)["patient_ref"]
    cid = ops.prepare_medication_request({"patient_ref": alex, "medication_id": "m-lisinopril"}, loaded, settings, NOW)["confirmation_id"]
    server.fail_put = [503, 503]
    with pytest.raises(FhirError):
        confirm(loaded, settings, alex, cid)
    assert confirm(loaded, settings, renee, cid) == {"status": "rejected", "reason_code": "invalid_confirmation"}
    assert confirm(loaded, settings, alex, cid)["status"] == "applied"


def test_cross_patient_read_returns_none(loaded):
    assert loaded.get_resource("p-001", "MedicationRequest", "m-lisinopril") is not None
    assert loaded.get_resource("p-003", "MedicationRequest", "m-lisinopril") is None
    assert loaded.get_resource("p-003", "Patient", "p-001") is None


def test_belongs_to_checks_references():
    assert belongs_to({"resourceType": "Appointment", "participant": [{"actor": {"reference": "Patient/p-1"}}]}, "p-1")
    assert belongs_to({"resourceType": "Coverage", "beneficiary": {"reference": "Patient/p-1"}}, "p-1")
    assert not belongs_to({"resourceType": "Condition", "subject": {"reference": "Patient/p-10"}}, "p-1")


def test_deployment_tag():
    assert deployment_tag("cc-demo-") == {"system": "urn:careconnect:deployment", "code": "demo"}


def test_prefix_rewrites_ids_and_references(aws_env, server, settings, bundles_dir):
    store = fhir_backend(aws_env, server, prefix="cc-demo-")
    loader.load(store, sorted(bundles_dir.glob("*.json")), settings, prefix="cc-demo-")
    ids = {r["id"] for r in server.of_type("Patient")}
    assert ids == {"cc-demo-p-001", "cc-demo-p-002", "cc-demo-p-003"}
    for med in server.of_type("MedicationRequest"):
        assert med["id"].startswith("cc-demo-")
        assert med["subject"]["reference"].startswith("Patient/cc-demo-")
        assert deployment_tag("cc-demo-") in med["meta"]["tag"]

    # New records written by a confirmed change get the prefix and tag too.
    ref = alex_ref(store, settings)
    cid = ops.prepare_medication_request({"patient_ref": ref, "medication_id": "cc-demo-m-lisinopril"}, store, settings, NOW)["confirmation_id"]
    applied = confirm(store, settings, ref, cid)
    assert applied["record_id"].startswith("cc-demo-")
    written = store.get_resource("cc-demo-p-001", "MedicationRequest", applied["record_id"])
    assert deployment_tag("cc-demo-") in written["meta"]["tag"]


def test_namespace_leaves_absolute_references():
    found = [{"resourceType": "Condition", "id": "c1", "subject": {"reference": "Patient/p1"},
              "evidence": [{"detail": [{"reference": "https://other.example/Observation/o1"}]}]}]
    out = loader.namespace(found, "cc-x-")
    assert out[0]["subject"]["reference"] == "Patient/cc-x-p1"
    assert out[0]["evidence"][0]["detail"][0]["reference"] == "https://other.example/Observation/o1"
    assert found[0]["id"] == "c1"  # input not mutated


def test_loader_writes_referenced_resources_first(aws_env, server, settings, tmp_path):
    # Strict servers (HAPI) reject a reference to a resource that doesn't exist yet.
    bundle = make_bundle("p-001")
    encounter = {"resourceType": "Encounter", "id": "e-1", "status": "finished", "subject": {"reference": "Patient/p-001"},
                 "meta": dict(bundle["entry"][0]["resource"]["meta"])}
    bundle["entry"][1]["resource"]["encounter"] = {"reference": "Encounter/e-1"}
    bundle["entry"].append({"resource": encounter, "request": {"method": "PUT", "url": "Encounter/e-1"}})
    bundle["entry"].reverse()  # Patient last, Encounter before nothing that needs it
    path = tmp_path / "p-001.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    assert server.strict
    loader.load(fhir_backend(aws_env, server), [path], settings)
    puts = [url for method, url in server.calls if method == "PUT"]
    assert "/Patient/" in puts[0]
    assert puts.index(next(u for u in puts if "/Encounter/" in u)) < puts.index(next(u for u in puts if "/MedicationRequest/" in u))
    assert len(server.of_type("MedicationRequest")) == 4


def test_untagged_bundle_refused_before_any_write(aws_env, server, settings, tmp_path):
    good = tmp_path / "a.json"
    good.write_text(json.dumps(make_bundle("p-001")), encoding="utf-8")
    bad_bundle = make_bundle("p-003")
    del bad_bundle["entry"][0]["resource"]["meta"]
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps(bad_bundle), encoding="utf-8")
    with pytest.raises(loader.UntaggedData):
        loader.load(fhir_backend(aws_env, server), [good, bad], settings)
    assert server.calls == []
    assert aws_env.scan(TableName=TABLE)["Items"] == []


def test_delete_external_removes_only_this_deployment(aws_env, server, settings, bundles_dir):
    store = fhir_backend(aws_env, server, prefix="cc-demo-")
    loader.load(store, sorted(bundles_dir.glob("*.json")), settings, prefix="cc-demo-")
    other = {"resourceType": "Patient", "id": "someone-else", "meta": {"tag": [deployment_tag("cc-other-")]}}
    server.store[("Patient", "someone-else")] = other

    counts = loader.delete_external(store.fhir, "cc-demo-")
    assert counts == {"MedicationRequest": 4, "Condition": 2, "Coverage": 2, "Patient": 3}
    assert list(server.store) == [("Patient", "someone-else")]
    deletes = [url for method, url in server.calls if method == "DELETE"]
    # Dependents before patients.
    assert all("/Patient/" not in u for u in deletes[:-3]) and all("/Patient/" in u for u in deletes[-3:])


def test_switching_record_store_removes_stale_lookups(aws_env, server, settings, bundles_dir):
    # Load onto a shared server (prefixed IDs), then onto a store without a prefix.
    paths = sorted(bundles_dir.glob("*.json"))
    loader.load(fhir_backend(aws_env, server, prefix="cc-demo-"), paths, settings, prefix="cc-demo-")
    store = fhir_backend(aws_env, FhirDouble())
    counts = loader.load(store, paths, settings)
    assert counts["stale_lookups_removed"] == 3
    # Verification sees one patient again, not the old prefixed copy too.
    assert ops.verify_patient({"family_name": "Testerson", "birth_date": "1970-05-06", "postal_code": "01906"},
                              store, settings, NOW)["status"] == "matched"
    # Reloading the same target removes nothing.
    assert loader.load(store, paths, settings)["stale_lookups_removed"] == 0
