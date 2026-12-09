#!/usr/bin/env python3
"""Generate and trim the synthetic FHIR patients for a scenario pack (00-foundations Requirement 5).

Usage:
    uv run scripts/build_synthetic_data.py generate --pack careconnect-health
    uv run scripts/build_synthetic_data.py build --pack careconnect-health --raw <synthea-output>/fhir

generate
    Downloads the pinned Synthea release (cached in ~/.cache/careconnect/),
    checks its SHA-256, runs it with the seeds, reference date and end date in
    data/generation.yaml, then runs "build" on the output. Run it with Java 17
    (newer Java versions may change Synthea's output), for example:
        PATH=/Library/Java/JavaVirtualMachines/amazon-corretto-17.jdk/Contents/Home/bin:$PATH \
            uv run scripts/build_synthetic_data.py generate --pack careconnect-health

build
    Post-processes Synthea output into journey/<pack>/data/fhir/<patient-id>.json:
    keeps only the resources the demo needs, removes identifiers and
    references to resources that aren't exported, strips Synthea's numeric
    name suffixes, applies the persona and duplicate-match settings from
    organization.yaml, and tags every resource HTEST (test health data).
    When generation.yaml has a trim.diagnostic_reports block, it also keeps a
    few DiagnosticReports per patient with their status, code, category and
    dates only (never result values, conclusions or narrative).
    The output is deterministic for the same input.

All data is synthetic. Never point this script at real patient data.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import EXIT_OK, REPO_ROOT, fail_usage, load_yaml  # noqa: E402

CACHE_DIR = Path.home() / ".cache" / "careconnect"
RELEASE_URL = "https://github.com/synthetichealth/synthea/releases/download/{version}/{asset}"

HTEST_TAG = {
    "system": "http://terminology.hl7.org/CodeSystem/v3-ActReason",
    "code": "HTEST",
    "display": "test health data",
}

# Order of resource types in each output bundle. New types go at the end so
# bundles built without them keep their order.
TYPE_ORDER = ["Patient", "Coverage", "Condition", "MedicationRequest", "AllergyIntolerance", "Encounter", "DiagnosticReport"]

# The only DiagnosticReport fields kept (trim.diagnostic_reports). Everything
# else, including result, presentedForm, conclusion, conclusionCode, media,
# performer, resultsInterpreter, identifier, extension and text, is dropped,
# so no result value or narrative survives.
REPORT_FIELDS = ("resourceType", "id", "status", "category", "code", "subject", "encounter",
                 "effectiveDateTime", "effectivePeriod", "issued")

# Fields dropped from every kept resource. Practitioner, Organization and
# Location aren't exported, so references to them can't resolve.
DROP_FIELDS = {
    "text", "participant", "serviceProvider", "location", "requester", "recorder", "asserter",
    "performer", "hospitalization", "identifier", "extension",
}

# Deterministic IDs for resources this script creates (Coverage).
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "careconnect:synthetic-data")

DIGITS = re.compile(r"\d+")


# --------------------------------------------------------------------------- helpers

def strip_digits(value: str) -> str:
    return DIGITS.sub("", value).strip()


def entry_ref(resource: dict) -> str:
    return f"{resource['resourceType']}/{resource['id']}"


def prune_references(node: Any, known: dict[str, str]) -> Any:
    """Rewrite resolvable references to Type/id. Return None for unresolvable ones so callers drop them."""
    if isinstance(node, dict):
        if "reference" in node and isinstance(node["reference"], str):
            ref = node["reference"]
            if ref.startswith("#"):
                return node
            target = known.get(ref) or (ref if ref in known.values() else None)
            if target is None:
                return None
            node = {**node, "reference": target}
            node.pop("display", None)
            return node
        result = {}
        for key, value in node.items():
            pruned = prune_references(value, known)
            if pruned is not None and pruned != [] and pruned != {}:
                result[key] = pruned
        return result
    if isinstance(node, list):
        items = [prune_references(item, known) for item in node]
        return [item for item in items if item is not None and item != {}]
    return node


def tag(resource: dict) -> dict:
    # Synthea's US Core profile claims are dropped: trimming removes fields US Core
    # requires (for example MedicationRequest.requester), and servers that validate
    # declared profiles, such as AWS HealthLake, would reject the resources.
    resource["meta"] = {"tag": [dict(HTEST_TAG)]}
    return resource


def status_code(concept: dict | None) -> str | None:
    if not concept:
        return None
    codings = concept.get("coding") or [{}]
    return codings[0].get("code")


def concept_text(concept: dict | None) -> str:
    if not concept:
        return ""
    return concept.get("text") or (concept.get("coding") or [{}])[0].get("display", "")


# --------------------------------------------------------------------------- per-patient trim

def clean_patient(patient: dict, name_override: dict | None, birth_date_override: str | None) -> dict:
    official = next((n for n in patient.get("name", []) if n.get("use") == "official"), (patient.get("name") or [{}])[0])
    name = {
        "use": "official",
        "family": strip_digits(official.get("family", "")),
        "given": [strip_digits(g) for g in official.get("given", [])],
    }
    if name_override:
        name["given"] = list(name_override["given"])
        name["family"] = name_override["family"]

    mrn = [
        {k: v for k, v in i.items() if k in ("system", "type", "value")}
        for i in patient.get("identifier", [])
        if status_code(i.get("type")) == "MR"
    ]
    address = [
        {k: v for k, v in a.items() if k in ("line", "city", "state", "postalCode", "country")}
        for a in patient.get("address", [])
    ]
    cleaned = {
        "resourceType": "Patient",
        "id": patient["id"],
        "meta": patient.get("meta", {}),
        "identifier": mrn,
        "name": [name],
        "telecom": [t for t in patient.get("telecom", []) if t.get("system") == "phone"],
        "gender": patient.get("gender"),
        "birthDate": birth_date_override or patient.get("birthDate"),
        "address": address,
    }
    if patient.get("communication"):
        cleaned["communication"] = patient["communication"]
    return cleaned


def trim_bundle(bundle: dict, settings: dict, overrides: dict[str, dict]) -> dict:
    """Return a trimmed PUT transaction bundle for one Synthea patient bundle."""
    trim = settings["trim"]
    resources = [e["resource"] for e in bundle["entry"]]
    by_full_url = {e["fullUrl"]: e["resource"] for e in bundle["entry"] if "fullUrl" in e}

    patient = next(r for r in resources if r["resourceType"] == "Patient")
    override = overrides.get(patient["id"], {})
    kept: list[dict] = [clean_patient(patient, override.get("name"), override.get("birth_date"))]

    encounters = sorted(
        (r for r in resources if r["resourceType"] == "Encounter"),
        key=lambda r: (r.get("period", {}).get("start", ""), r["id"]),
    )[-trim["recent_encounters"]:]
    kept_encounter_ids = {r["id"] for r in encounters}

    excluded = tuple(trim["exclude_condition_suffixes"])
    conditions = [
        r for r in resources
        if r["resourceType"] == "Condition"
        and status_code(r.get("clinicalStatus")) in trim["condition_status"]
        and not concept_text(r.get("code")).endswith(excluded)
    ]
    medications = [
        r for r in resources
        if r["resourceType"] == "MedicationRequest" and r.get("status") in trim["medication_status"]
    ]
    allergies = [r for r in resources if r["resourceType"] == "AllergyIntolerance"]

    coverage = None
    eobs = sorted(
        (r for r in resources if r["resourceType"] == "ExplanationOfBenefit"),
        key=lambda r: (r.get("billablePeriod", {}).get("start", ""), r["id"]),
    )
    if eobs:
        contained = next((c for c in eobs[-1].get("contained", []) if c.get("resourceType") == "Coverage"), None)
        if contained:
            coverage = {
                "resourceType": "Coverage",
                "id": str(uuid.uuid5(NAMESPACE, f"{patient['id']}/coverage")),
                "status": contained.get("status", "active"),
                "type": contained.get("type", {"text": "Unknown"}),
                "beneficiary": {"reference": f"Patient/{patient['id']}"},
                "payor": [{"display": p.get("display", "Unknown")} for p in contained.get("payor", [])] or [{"display": "Unknown"}],
            }

    for resource in conditions + medications + allergies + encounters:
        item = {k: copy.deepcopy(v) for k, v in resource.items() if k not in DROP_FIELDS}
        kept.append(item)
    if coverage:
        kept.append(coverage)
    report_rules = trim.get("diagnostic_reports")
    if report_rules:
        kept += select_reports(resources, report_rules)

    # Map every original reference form to Type/id for resources we kept.
    kept_refs = {entry_ref(r) for r in kept}
    known: dict[str, str] = {}
    for full_url, resource in by_full_url.items():
        ref = entry_ref(resource)
        if ref in kept_refs:
            known[full_url] = ref
            known[ref] = ref

    # Encounter references are only valid if the encounter was kept.
    for full_url, resource in by_full_url.items():
        if resource["resourceType"] == "Encounter" and resource["id"] not in kept_encounter_ids:
            known.pop(full_url, None)

    entries = []
    for resource in kept:
        cleaned = prune_references(resource, known)
        if report_rules and cleaned["resourceType"] == "DiagnosticReport":
            mark_reviewed(cleaned, report_rules)
        cleaned = tag(cleaned)
        entries.append({
            "fullUrl": f"urn:uuid:{cleaned['id']}",
            "resource": cleaned,
            "request": {"method": "PUT", "url": entry_ref(cleaned)},
        })
    entries.sort(key=lambda e: (TYPE_ORDER.index(e["resource"]["resourceType"]), e["resource"]["id"]))
    return {"resourceType": "Bundle", "type": "transaction", "meta": {"tag": [dict(HTEST_TAG)]}, "entry": entries}


def report_time(report: dict) -> tuple[str, str]:
    return (report.get("issued", ""), report.get("effectiveDateTime", ""))


def select_reports(resources: list[dict], rules: dict) -> list[dict]:
    """The patient's newest report per code in the listed categories, at most max_reports, status and dates only."""
    categories = set(rules["categories"])
    latest: dict[str, dict] = {}
    for report in resources:
        if report["resourceType"] != "DiagnosticReport":
            continue
        codes = {c.get("code") for cat in report.get("category", []) for c in cat.get("coding", [])}
        if not codes & categories:
            continue
        key = status_code(report.get("code")) or concept_text(report.get("code"))
        best = latest.get(key)
        if best is None or (report_time(report), report["id"]) > (report_time(best), best["id"]):
            latest[key] = report
    newest = sorted(latest.values(), key=lambda r: (report_time(r), r["id"]), reverse=True)[:rules["max_reports"]]
    overrides = rules.get("status_overrides") or {}
    out = []
    for report in newest:
        item = {k: copy.deepcopy(report[k]) for k in REPORT_FIELDS if k in report}
        item["status"] = overrides.get(report["id"], item.get("status"))
        out.append(item)
    return out


def mark_reviewed(report: dict, rules: dict) -> None:
    """A synthetic reviewer marker on final reports issued before the cutoff (no Practitioner reference)."""
    if report.get("status") == "final" and report.get("issued", "")[:10] < rules["reviewed_before"]:
        report["resultsInterpreter"] = [{"display": rules["reviewer_display"]}]


def build_overrides(raw_bundles: list[dict], organization: dict) -> dict[str, dict]:
    """Persona display name, and the duplicate-match patient's name and birth date."""
    persona = organization["persona"]
    duplicate_id = organization["duplicate_match"]["patient_id"]
    patients = {
        r["id"]: r
        for b in raw_bundles
        for r in (e["resource"] for e in b["entry"])
        if r["resourceType"] == "Patient"
    }
    if persona["patient_id"] not in patients:
        raise KeyError(f"persona patient_id {persona['patient_id']} not found in Synthea output")
    if duplicate_id not in patients:
        raise KeyError(f"duplicate_match patient_id {duplicate_id} not found in Synthea output")
    name = {"given": persona["given"], "family": persona["family"]}
    return {
        persona["patient_id"]: {"name": name},
        duplicate_id: {"name": name, "birth_date": patients[persona["patient_id"]]["birthDate"]},
    }


def build(pack_dir: Path, raw_dir: Path) -> list[Path]:
    settings = load_yaml(pack_dir / "data" / "generation.yaml")
    organization = load_yaml(pack_dir / "organization.yaml")
    raw_files = sorted(
        p for p in raw_dir.glob("*.json")
        if not p.name.startswith(("hospitalInformation", "practitionerInformation"))
    )
    raw_bundles = [json.loads(p.read_text(encoding="utf-8")) for p in raw_files]
    if len(raw_bundles) != settings["synthea"]["population"]:
        raise ValueError(f"expected {settings['synthea']['population']} patient bundles, found {len(raw_bundles)}")
    overrides = build_overrides(raw_bundles, organization)

    out_dir = pack_dir / "data" / "fhir"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.json"):
        old.unlink()
    written = []
    for bundle in raw_bundles:
        trimmed = trim_bundle(bundle, settings, overrides)
        patient_id = trimmed["entry"][0]["resource"]["id"]
        path = out_dir / f"{patient_id}.json"
        path.write_text(json.dumps(trimmed, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
    return written


# --------------------------------------------------------------------------- generate

def synthea_jar(settings: dict) -> Path:
    synthea = settings["synthea"]
    jar = CACHE_DIR / f"synthea-{synthea['version'].lstrip('v')}.jar"
    if not jar.exists():
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        url = RELEASE_URL.format(version=synthea["version"], asset=synthea["asset"])
        print(f"downloading {url}")
        with urllib.request.urlopen(url) as response, jar.open("wb") as handle:  # noqa: S310 - pinned https URL
            shutil.copyfileobj(response, handle)
    digest = hashlib.sha256(jar.read_bytes()).hexdigest()
    if digest != synthea["sha256"]:
        jar.unlink()
        raise RuntimeError("Synthea jar checksum mismatch; deleted the download. Check generation.yaml")
    return jar


def generate(pack_dir: Path) -> list[Path]:
    if shutil.which("java") is None:
        raise RuntimeError("Java 17 or later is required to run Synthea")
    settings = load_yaml(pack_dir / "data" / "generation.yaml")
    synthea = settings["synthea"]
    jar = synthea_jar(settings)
    with tempfile.TemporaryDirectory(prefix="careconnect-synthea-") as tmp:
        command = [
            "java", "-jar", str(jar),
            "-c", str(pack_dir / "data" / synthea["properties"]),
            "-p", str(synthea["population"]),
            "-s", str(synthea["seed"]),
            "-cs", str(synthea["clinician_seed"]),
            "-r", str(synthea["reference_date"]),
        ]
        if synthea.get("end_date"):
            # Fixes the simulation end; without it Synthea simulates up to today.
            command += ["-e", str(synthea["end_date"])]
        command += [f"--exporter.baseDirectory={tmp}", synthea["state"]]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError("Synthea failed:\n" + result.stdout[-2000:] + result.stderr[-2000:])
        return build(pack_dir, Path(tmp) / "fhir")


# --------------------------------------------------------------------------- CLI

def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_gen = sub.add_parser("generate")
    p_gen.add_argument("--pack", required=True)
    p_build = sub.add_parser("build")
    p_build.add_argument("--pack", required=True)
    p_build.add_argument("--raw", required=True, type=Path)
    args = parser.parse_args(argv)

    pack_dir = REPO_ROOT / "journey" / args.pack
    if not (pack_dir / "data" / "generation.yaml").exists():
        return fail_usage(f"{pack_dir}/data/generation.yaml not found")
    try:
        written = generate(pack_dir) if args.command == "generate" else build(pack_dir, args.raw)
    except (RuntimeError, KeyError, ValueError) as exc:
        return fail_usage(str(exc))
    print(f"wrote {len(written)} patient bundles to {pack_dir / 'data' / 'fhir'}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
