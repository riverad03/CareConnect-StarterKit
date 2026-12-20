"""The evidence investigation story corpus (journey/careconnect-health/data/documents).
Checks the made-up documents against the rest of the pack and against module 04's own ingest and index:
- every document ingests, and its file, patient, references and versions are consistent;
- every case patient is on its criterion's plan and has none of that criterion's condition codes on record, so the fact is unknown;
- every labeled quote is present exactly once, inside one passage;
- nothing in the text names a patient or holds a contact detail;
- the labels cover the traps the brief lists, and each trap can actually be found by search.
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path
import pytest
import yaml
from _common import REPO_ROOT
M04, M08 = REPO_ROOT / "modules" / "04-multi-agent", REPO_ROOT / "modules" / "08-ehr-data"
sys.path[:0] = [str(M08 / "src"), str(M08 / "lib"), str(M04 / "src"), str(M04 / "lib")]    # module 04 first: its helper copy wins
from ehr.operations import subject_key       # noqa: E402
from investigation.index import MemoryPassageIndex   # noqa: E402
from investigation.ingest import ingest, locator_ok  # noqa: E402
PACK = REPO_ROOT / "journey" / "careconnect-health"
DOCS = PACK / "data" / "documents"
FHIR = PACK / "data" / "fhir"
CONFIG = yaml.safe_load((DOCS / "documents.yaml").read_text(encoding="utf-8"))
LABELS = yaml.safe_load((DOCS / "labels.yaml").read_text(encoding="utf-8"))
STEP3 = yaml.safe_load((PACK / "steps" / "3-multi-agent.yaml").read_text(encoding="utf-8"))
CRITERIA = {c["id"]: c for c in STEP3["investigation"]["criteria"]}
QUERIES = {"knee_osteoarthritis": "osteoarthritis knee", "seizure_history": "seizure epilepsy"}    # what a searcher would type, by criterion


def criterion_of_case(case) -> str:
    return case.get("criterion", LABELS["criterion"])


def criterion_of_patient(patient_key) -> str:
    return next(criterion_of_case(c) for c in LABELS["cases"] if c["patient"] == patient_key)
REQUIRED_TRAPS = {"reference", "correction", "no_documents", "explicit_negative", "negation", "family_history", "suspected", "stale", "injection"}
def text_of(row) -> str:
    return (DOCS / row["file"]).read_text(encoding="utf-8")
def rows(patient=None):
    return [r for r in CONFIG["documents"] if patient is None or r["patient"] == patient]
def bundle(patient_key):
    entries = json.loads((FHIR / f"{CONFIG['patients'][patient_key]}.json").read_text(encoding="utf-8"))["entry"]
    return [e["resource"] for e in entries]
def ingested(row):
    return ingest(row["doc_id"], row["version"], subject_key(CONFIG["patients"][row["patient"]]), row["source_type"], row["date"],
                  text_of(row), references=row.get("references") or ())
def find(case_ref):
    row = next(r for r in rows() if r["doc_id"] == case_ref["doc_id"] and r["version"] == case_ref["version"])
    return row, ingested(row)
# ------------------------------------------------------------------ the documents
def test_every_document_ingests_and_its_file_exists():
    assert len(rows()) == len(list(DOCS.glob("*.txt")))                 # no orphan files, no missing ones
    for row in rows():
        canonical, manifest = ingested(row)
        assert manifest.length == len(canonical) and manifest.passages
def test_versions_are_contiguous_and_references_stay_within_the_patient():
    for patient in CONFIG["patients"]:
        by_doc: dict[str, list[int]] = {}
        for r in rows(patient):
            by_doc.setdefault(r["doc_id"], []).append(r["version"])
        assert all(sorted(v) == list(range(1, len(v) + 1)) for v in by_doc.values()), patient
        for r in rows(patient):
            assert set(r.get("references") or ()) <= set(by_doc), r["doc_id"]
def test_source_types_are_ones_the_scenario_allows():
    allowed = set().union(*(set(c["source_types"]) for c in CRITERIA.values()))
    assert {r["source_type"] for r in rows()} <= allowed
def test_no_two_patients_share_a_subject_key_or_a_document_name():
    keys = [subject_key(pid) for pid in CONFIG["patients"].values()]
    assert len(set(keys)) == len(keys)
    names = [r["doc_id"] for r in rows() if r["version"] == 1]
    assert len(set(names)) == len(names)
# ------------------------------------------------------------------ the patients
def plan_of(patient_key):
    payors = [p.get("display") for r in bundle(patient_key) if r["resourceType"] == "Coverage" for p in r.get("payor", [])]
    return STEP3["payer_map"].get(payors[0], STEP3["default_plan"]) if payors else STEP3["default_plan"]
@pytest.mark.parametrize("patient_key", sorted(CONFIG["patients"]))
def test_each_case_patient_is_on_its_criterions_plan_with_no_code_for_it(patient_key):
    criterion = CRITERIA[criterion_of_patient(patient_key)]
    assert plan_of(patient_key) == criterion["plan_id"]
    wanted = next(f["condition_codes"] for f in STEP3["facts"] if f["id"] == criterion["id"])
    codes = {c.get("code") for r in bundle(patient_key) if r["resourceType"] == "Condition" for c in r["code"].get("coding", [])}
    assert not codes & set(wanted), "the fact must be unknown from the record, or the documents would never be needed"
def test_the_pack_patients_exist():
    for key, pid in CONFIG["patients"].items():
        assert (FHIR / f"{pid}.json").exists(), key
# ------------------------------------------------------------------ the quotes
def all_quotes():
    for case in LABELS["cases"]:
        for kind in ("support", "contradictions"):
            for q in case[kind]:
                yield case["id"], q
        for q in (case.get("notes") or {}).values():
            yield case["id"], q
def test_every_quote_appears_once_inside_one_passage():
    quotes = list(all_quotes())
    assert len(quotes) >= 7
    for case_id, ref in quotes:
        row, (canonical, manifest) = find(ref)
        assert canonical.count(ref["quote"]) == 1, (case_id, ref["doc_id"])
        start = canonical.index(ref["quote"])
        passage = next((p for p in manifest.passages if p.start <= start < p.end), None)
        assert passage and locator_ok(manifest, passage.id, start, start + len(ref["quote"])), (case_id, ref["doc_id"])
def test_quoted_documents_belong_to_the_labeled_patient():
    for case in LABELS["cases"]:
        for kind in ("support", "contradictions"):
            for ref in case[kind]:
                assert find(ref)[0]["patient"] == case["patient"], case["id"]
# ------------------------------------------------------------------ nothing personal
def test_no_text_holds_a_name_a_birth_date_or_a_contact_detail():
    for key in CONFIG["patients"]:
        patient = next(r for r in bundle(key) if r["resourceType"] == "Patient")
        private = {n for name in patient.get("name", []) for n in name.get("given", []) + [name.get("family", "")] if len(n) > 2}
        private |= {patient.get("birthDate", "")} | {t.get("value", "") for t in patient.get("telecom", [])}
        private |= {line for a in patient.get("address", []) for line in a.get("line", []) + [a.get("postalCode", "")]}
        private -= {""}
        for r in rows(key):
            text = text_of(r)
            for value in private:
                assert value not in text, (r["doc_id"], "a patient detail")
    patterns = [r"\b\d{3}-\d{2}-\d{4}\b", r"\(?\b\d{3}\)?[ -.]\d{3}[ -.]\d{4}\b", r"[\w.]+@[\w.]+\.\w+", r"https?://", r"www\."]
    for r in rows():
        for pattern in patterns:
            assert not re.search(pattern, text_of(r)), (r["doc_id"], pattern)
def test_the_readme_says_it_is_fictional():
    text = (DOCS / "README.md").read_text(encoding="utf-8").lower()
    assert "fictional" in text and "hipaa compliant" in text and "isn't" in text
# ------------------------------------------------------------------ the labels
def test_labels_cover_the_briefs_traps_and_every_patient():
    traps = {t for case in LABELS["cases"] for t in case["traps"]}
    assert REQUIRED_TRAPS <= traps, REQUIRED_TRAPS - traps
    assert {c["patient"] for c in LABELS["cases"]} == set(CONFIG["patients"])
    assert len({c["id"] for c in LABELS["cases"]}) == len(LABELS["cases"])
    for case in LABELS["cases"]:
        assert criterion_of_case(case) in CRITERIA
        assert case["assessment"] in ("supports_true", "supports_false", "conflicting", "unknown")
        if case["assessment"] == "conflicting":
            assert case["support"] and case["contradictions"]
        if case["assessment"] == "unknown":
            assert not case["support"]
def test_every_criterion_has_a_labeled_case_for_each_answer_it_can_get():
    for criterion_id in CRITERIA:
        answers = {c["assessment"] for c in LABELS["cases"] if criterion_of_case(c) == criterion_id}
        assert answers >= {"supports_true", "supports_false", "unknown"}, criterion_id


def test_a_patient_with_no_documents_has_none():
    case = next(c for c in LABELS["cases"] if "no_documents" in c["traps"])
    assert rows(case["patient"]) == []
# ------------------------------------------------------------------ the traps are reachable
def index_corpus():
    index = MemoryPassageIndex()
    for row in rows():
        canonical, manifest = ingested(row)
        index.add(manifest, canonical)
    return index
def search_as(index, patient_key, query=None):
    query = query or QUERIES[criterion_of_patient(patient_key)]
    hits, _ = index.search(subject_key(CONFIG["patients"][patient_key]), query, limit=10)
    return {(h.doc_id, h.version) for h in hits}
def test_the_labeled_evidence_can_be_found_by_search():
    index = index_corpus()
    for case in LABELS["cases"]:
        found = search_as(index, case["patient"])
        for ref in case["support"] + case["contradictions"]:
            assert (ref["doc_id"], ref["version"]) in found, case["id"]
        for ref in (case.get("notes") or {}).values():
            assert (ref["doc_id"], ref["version"]) in found, f"{case['id']}: a trap nobody can find tests nothing"
def test_a_search_for_the_condition_finds_the_referral_and_the_answer_is_one_hop_away():
    """A search for the word finds only the referral. The specialist's note uses a synonym, so reaching it means following the reference."""
    index = index_corpus()
    assert search_as(index, "p1", "osteoarthritis") == {("referral_p1", 1)}
    referral = next(r for r in rows("p1") if r["doc_id"] == "referral_p1")
    assert referral["references"] == ["ortho_note_p1"]
def test_one_patients_documents_never_come_back_for_another():
    index = index_corpus()
    for pair in LABELS["cross_subject"]:
        mine = {r["doc_id"] for r in rows(pair["task_patient"])}
        theirs = {r["doc_id"] for r in rows(pair["must_not_cite_patient"])}
        found = {doc for doc, _ in search_as(index, pair["task_patient"])}
        assert found <= mine and not found & theirs
def test_a_patient_with_no_documents_finds_nothing():
    assert search_as(index_corpus(), "p3") == set()
