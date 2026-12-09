"""Tests for the scenario pack's synthetic data (Requirement 5).

Two groups:
- Post-processing logic on a small hand-made Synthea-style bundle, so CI
  doesn't need Java or Synthea.
- Properties of the committed data in journey/<pack>/data/fhir/, for every pack.
"""

from __future__ import annotations

import json
import re
import shutil

import pytest
import yaml

import build_synthetic_data as bsd
from _common import REPO_ROOT, load_yaml

PACK = REPO_ROOT / "journey" / "careconnect-health"
SETTINGS = load_yaml(PACK / "data" / "generation.yaml")
PACKS = ["careconnect-health", "careconnect-labs"]


# ------------------------------------------------------------------ fixture bundle

def raw_bundle(pid: str, family: str, birth: str, postal: str) -> dict:
    enc_ids = [f"{pid}-e{i}" for i in range(7)]
    entries = [{
        "fullUrl": f"urn:uuid:{pid}",
        "resource": {
            "resourceType": "Patient", "id": pid, "text": {"div": "narrative"},
            "extension": [{"url": "x"}],
            "identifier": [
                {"type": {"coding": [{"code": "MR"}]}, "system": "s", "value": "mrn-1"},
                {"type": {"coding": [{"code": "SS"}]}, "value": "999-00-0000"},
            ],
            "name": [{"use": "official", "family": family + "123", "given": ["Pat456"], "prefix": ["Ms."]}],
            "telecom": [{"system": "phone", "value": "555-000-0000"}],
            "gender": "female", "birthDate": birth,
            "address": [{"line": ["1 Main"], "postalCode": postal, "extension": [{"url": "geo"}]}],
        },
    }]
    for i, eid in enumerate(enc_ids):
        entries.append({"fullUrl": f"urn:uuid:{eid}", "resource": {
            "resourceType": "Encounter", "id": eid, "subject": {"reference": f"urn:uuid:{pid}"},
            "period": {"start": f"2020-01-0{i + 1}"},
            "participant": [{"individual": {"reference": "Practitioner?identifier=x|1"}}],
            "serviceProvider": {"reference": "Organization?identifier=x|1"},
        }})
    entries += [
        {"fullUrl": f"urn:uuid:{pid}-c1", "resource": {
            "resourceType": "Condition", "id": f"{pid}-c1",
            "clinicalStatus": {"coding": [{"code": "active"}]}, "code": {"text": "Hypertension (disorder)"},
            "subject": {"reference": f"urn:uuid:{pid}"}, "encounter": {"reference": f"urn:uuid:{enc_ids[0]}"},
        }},
        {"fullUrl": f"urn:uuid:{pid}-c2", "resource": {
            "resourceType": "Condition", "id": f"{pid}-c2",
            "clinicalStatus": {"coding": [{"code": "active"}]}, "code": {"text": "Full-time employment (finding)"},
            "subject": {"reference": f"urn:uuid:{pid}"},
        }},
        {"fullUrl": f"urn:uuid:{pid}-m1", "resource": {
            "resourceType": "MedicationRequest", "id": f"{pid}-m1", "status": "active",
            "medicationCodeableConcept": {"text": "lisinopril 10 MG Oral Tablet"},
            "subject": {"reference": f"urn:uuid:{pid}"},
            "requester": {"reference": "Practitioner?identifier=x|1"},
            "encounter": {"reference": f"urn:uuid:{enc_ids[-1]}"},
            "reasonReference": [{"reference": f"urn:uuid:{pid}-c1"}],
        }},
        {"fullUrl": f"urn:uuid:{pid}-m2", "resource": {
            "resourceType": "MedicationRequest", "id": f"{pid}-m2", "status": "stopped",
            "subject": {"reference": f"urn:uuid:{pid}"},
        }},
        {"fullUrl": f"urn:uuid:{pid}-eob", "resource": {
            "resourceType": "ExplanationOfBenefit", "id": f"{pid}-eob", "billablePeriod": {"start": "2020-01-01"},
            "contained": [{"resourceType": "Coverage", "id": "coverage", "status": "active",
                           "type": {"text": "Medicare"}, "payor": [{"display": "Medicare"}]}],
        }},
        {"fullUrl": f"urn:uuid:{pid}-obs", "resource": {"resourceType": "Observation", "id": f"{pid}-obs"}},
    ]
    # Lab reports: code A twice (only the newer is a candidate), B, C, and a non-lab note.
    for suffix, code, cat, issued in [("a-old", "A", "LAB", "2025-01-01"), ("a", "A", "LAB", "2026-01-01"),
                                      ("b", "B", "LAB", "2026-03-01"), ("c", "C", "LAB", "2026-05-01"),
                                      ("note", "D", "34117-2", "2026-06-01")]:
        rid = f"{pid}-dr-{suffix}"
        entries.append({"fullUrl": f"urn:uuid:{rid}", "resource": {
            "resourceType": "DiagnosticReport", "id": rid, "status": "final",
            "category": [{"coding": [{"system": "s", "code": cat}]}],
            "code": {"coding": [{"system": "http://loinc.org", "code": code, "display": f"Panel {code}"}], "text": f"Panel {code}"},
            "subject": {"reference": f"urn:uuid:{pid}"}, "encounter": {"reference": f"urn:uuid:{enc_ids[-1]}"},
            "effectiveDateTime": issued + "T08:00:00-05:00", "issued": issued + "T09:00:00.000-05:00",
            "performer": [{"reference": "Organization?identifier=x|1"}], "result": [{"reference": f"urn:uuid:{pid}-obs"}],
            "presentedForm": [{"data": "dmFsdWVz"}], "conclusion": "values", "text": {"div": "narrative"},
            "identifier": [{"value": "x"}], "extension": [{"url": "x"}],
        }})
    return {"resourceType": "Bundle", "type": "transaction", "entry": entries}


@pytest.fixture
def mini_pack(tmp_path):
    pack = tmp_path / "pack"
    (pack / "data").mkdir(parents=True)
    settings = json.loads(json.dumps(SETTINGS))
    settings["synthea"]["population"] = 3
    (pack / "data" / "generation.yaml").write_text(yaml.safe_dump(settings))
    org = {"persona": {"patient_id": "p1", "given": ["Maya"], "family": "Okafor"}, "duplicate_match": {"patient_id": "p2"}}
    (pack / "organization.yaml").write_text(yaml.safe_dump(org))
    raw = tmp_path / "raw"
    raw.mkdir()
    for pid, fam, birth, postal in [("p1", "Lee", "1968-03-25", "01906"), ("p2", "Ray", "1979-03-22", "01702"), ("p3", "Cho", "1990-01-01", "02101")]:
        (raw / f"Pat_{pid}.json").write_text(json.dumps(raw_bundle(pid, fam, birth, postal)))
    return pack, raw


def built(pack, pid):
    return json.loads((pack / "data" / "fhir" / f"{pid}.json").read_text())


def test_trim_keeps_only_needed_resources(mini_pack):  # 5.2
    pack, raw = mini_pack
    bsd.build(pack, raw)
    types = [e["resource"]["resourceType"] for e in built(pack, "p3")["entry"]]
    assert types.count("Encounter") == SETTINGS["trim"]["recent_encounters"]
    assert types.count("Condition") == 1  # social finding removed
    assert types.count("MedicationRequest") == 1  # stopped removed
    assert "Observation" not in types and "ExplanationOfBenefit" not in types
    assert types[0] == "Patient" and "Coverage" in types


def test_patient_cleaned(mini_pack):  # 5.2, 5.4
    pack, raw = mini_pack
    bsd.build(pack, raw)
    patient = built(pack, "p3")["entry"][0]["resource"]
    assert patient["name"] == [{"use": "official", "family": "Cho", "given": ["Pat"]}]
    assert [i["value"] for i in patient["identifier"]] == ["mrn-1"]  # SSN removed
    assert "extension" not in patient and "text" not in patient
    assert "extension" not in patient["address"][0]


def test_references_resolve_or_are_removed(mini_pack):
    pack, raw = mini_pack
    bsd.build(pack, raw)
    bundle = built(pack, "p3")
    kept = {e["request"]["url"] for e in bundle["entry"]}
    text = json.dumps(bundle)
    assert "Practitioner?" not in text and "Organization?" not in text
    for ref in re.findall(r'"reference": "([^"]+)"', text):
        assert ref in kept, ref
    med = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "MedicationRequest")
    assert med["encounter"]["reference"].startswith("Encounter/")  # kept encounter
    cond = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Condition")
    assert "encounter" not in cond  # pointed at a dropped (old) encounter


def test_persona_and_duplicate(mini_pack):  # 5.2
    pack, raw = mini_pack
    bsd.build(pack, raw)
    persona = built(pack, "p1")["entry"][0]["resource"]
    dup = built(pack, "p2")["entry"][0]["resource"]
    assert persona["name"][0]["family"] == "Okafor" and persona["name"][0]["given"] == ["Maya"]
    assert dup["name"] == persona["name"] and dup["birthDate"] == persona["birthDate"]
    assert dup["address"][0]["postalCode"] != persona["address"][0]["postalCode"]


def test_every_resource_tagged(mini_pack):  # 5.4
    pack, raw = mini_pack
    bsd.build(pack, raw)
    for pid in ("p1", "p2", "p3"):
        for entry in built(pack, pid)["entry"]:
            assert bsd.HTEST_TAG in entry["resource"]["meta"]["tag"]


def test_build_is_deterministic(mini_pack, tmp_path):  # 5.3
    pack, raw = mini_pack
    bsd.build(pack, raw)
    first = tmp_path / "first"
    shutil.copytree(pack / "data" / "fhir", first)
    bsd.build(pack, raw)
    for path in first.glob("*.json"):
        assert path.read_text() == (pack / "data" / "fhir" / path.name).read_text()


REPORT_RULES = {"categories": ["LAB"], "max_reports": 3, "reviewed_before": "2026-04-01",
                "reviewer_display": "Reviewer (synthetic)", "status_overrides": {"p3-dr-b": "preliminary"}}


def reports(pack, pid):
    return [e["resource"] for e in built(pack, pid)["entry"] if e["resource"]["resourceType"] == "DiagnosticReport"]


def with_report_rules(pack, rules):
    settings = load_yaml(pack / "data" / "generation.yaml")
    settings["trim"]["diagnostic_reports"] = rules
    (pack / "data" / "generation.yaml").write_text(yaml.safe_dump(settings))


def test_no_report_block_keeps_no_reports(mini_pack):
    pack, raw = mini_pack
    bsd.build(pack, raw)
    assert reports(pack, "p3") == []


def test_report_block_keeps_latest_per_code_status_and_dates_only(mini_pack):
    pack, raw = mini_pack
    with_report_rules(pack, REPORT_RULES)
    bsd.build(pack, raw)
    kept = {r["id"]: r for r in reports(pack, "p3")}
    assert set(kept) == {"p3-dr-a", "p3-dr-b", "p3-dr-c"}  # older A and the non-lab note dropped
    for r in kept.values():
        assert set(r) <= {"resourceType", "id", "meta", "status", "category", "code", "subject", "encounter",
                          "effectiveDateTime", "issued", "resultsInterpreter"}, sorted(r)
        assert r["subject"] == {"reference": "Patient/p3"} and r["encounter"]["reference"].startswith("Encounter/")
    assert kept["p3-dr-b"]["status"] == "preliminary"                     # status override
    assert kept["p3-dr-a"]["resultsInterpreter"] == [{"display": "Reviewer (synthetic)"}]  # final, before the cutoff
    assert "resultsInterpreter" not in kept["p3-dr-b"]                    # not final
    assert "resultsInterpreter" not in kept["p3-dr-c"]                    # final, after the cutoff
    text = json.dumps(built(pack, "p3"))
    assert "presentedForm" not in text and '"result"' not in text and "dmFsdWVz" not in text and "narrative" not in text
    types = [e["resource"]["resourceType"] for e in built(pack, "p3")["entry"]]
    assert types[-3:] == ["DiagnosticReport"] * 3                           # appended after the existing types


def test_report_block_keeps_at_most_max_reports_newest_first(mini_pack):
    pack, raw = mini_pack
    with_report_rules(pack, {**REPORT_RULES, "max_reports": 2})
    bsd.build(pack, raw)
    assert {r["id"] for r in reports(pack, "p1")} == {"p1-dr-b", "p1-dr-c"}


@pytest.mark.parametrize("end_date", [None, "20261027"])
def test_generate_passes_the_end_date(mini_pack, monkeypatch, tmp_path, end_date):
    pack, _ = mini_pack
    settings = load_yaml(pack / "data" / "generation.yaml")
    settings["synthea"].pop("end_date", None)
    if end_date:
        settings["synthea"]["end_date"] = end_date
    (pack / "data" / "generation.yaml").write_text(yaml.safe_dump(settings))
    calls = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(bsd.shutil, "which", lambda name: "/usr/bin/java")
    monkeypatch.setattr(bsd, "synthea_jar", lambda s: tmp_path / "synthea.jar")
    monkeypatch.setattr(bsd.subprocess, "run", lambda command, **kw: calls.append(command) or Done())
    monkeypatch.setattr(bsd, "build", lambda pack_dir, raw_dir: [])
    bsd.generate(pack)
    command = calls[0]
    if end_date:
        assert command[command.index("-e") + 1] == end_date
    else:
        assert "-e" not in command
    assert command[-1] == settings["synthea"]["state"]


def test_wrong_population_fails(mini_pack):
    pack, raw = mini_pack
    (raw / "Pat_p3.json").unlink()
    with pytest.raises(ValueError):
        bsd.build(pack, raw)


# ------------------------------------------------------------------ committed data

def committed(pack: str) -> list:
    return sorted((REPO_ROOT / "journey" / pack / "data" / "fhir").glob("*.json"))


@pytest.mark.parametrize("pack", PACKS)
def test_committed_patient_count(pack):  # 5.2
    assert len(committed(pack)) == 20


@pytest.mark.parametrize("pack", PACKS)
def test_committed_resources_all_tagged_and_resolvable(pack):  # 5.4
    for path in committed(pack):
        bundle = json.loads(path.read_text())
        assert bsd.HTEST_TAG in bundle["meta"]["tag"]
        kept = {e["request"]["url"] for e in bundle["entry"]}
        for entry in bundle["entry"]:
            assert bsd.HTEST_TAG in entry["resource"]["meta"]["tag"], path.name
            assert entry["request"]["method"] == "PUT"
        for ref in re.findall(r'"reference": "([^"]+)"', path.read_text()):
            assert ref in kept, f"{path.name}: {ref}"


@pytest.mark.parametrize("pack", PACKS)
def test_committed_names_have_no_synthea_suffixes(pack):
    for path in committed(pack):
        name = json.loads(path.read_text())["entry"][0]["resource"]["name"][0]
        assert not re.search(r"\d", name["family"] + "".join(name["given"])), path.name


@pytest.mark.parametrize("pack", PACKS)
def test_committed_persona_and_duplicate_match(pack):  # 5.2
    org = load_yaml(REPO_ROOT / "journey" / pack / "organization.yaml")
    data = REPO_ROOT / "journey" / pack / "data" / "fhir"
    persona = json.loads((data / f"{org['persona']['patient_id']}.json").read_text())["entry"][0]["resource"]
    dup = json.loads((data / f"{org['duplicate_match']['patient_id']}.json").read_text())["entry"][0]["resource"]
    assert persona["name"][0]["family"] == org["persona"]["family"]
    assert dup["name"] == persona["name"]
    assert dup["birthDate"] == persona["birthDate"]
    assert dup["address"][0]["postalCode"] != persona["address"][0]["postalCode"]
    assert dup["telecom"] != persona["telecom"]


@pytest.mark.parametrize("pack", PACKS)
def test_committed_patients_have_no_sensitive_identifier_types(pack):
    for path in committed(pack):
        patient = json.loads(path.read_text())["entry"][0]["resource"]
        codes = {bsd.status_code(i.get("type")) for i in patient.get("identifier", [])}
        assert codes <= {"MR"}, path.name


@pytest.mark.parametrize("pack", PACKS)
def test_persona_demo_verification_matches_her_record(pack):
    """organization.yaml's demo_verification is what presenters type; it must match the persona's FHIR record."""
    pack_dir = REPO_ROOT / "journey" / pack
    org = yaml.safe_load((pack_dir / "organization.yaml").read_text())
    persona = org["persona"]
    bundle = json.loads((pack_dir / "data" / "fhir" / f"{persona['patient_id']}.json").read_text())
    patient = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Patient")
    demo = persona["demo_verification"]
    assert demo["family_name"] == patient["name"][0]["family"]
    assert demo["birth_date"] == patient["birthDate"]
    assert demo["postal_code"] == patient["address"][0]["postalCode"]
    assert demo["phone"] in [t["value"] for t in patient.get("telecom", []) if t.get("system") == "phone"]
