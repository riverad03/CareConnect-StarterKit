"""scripts/load_documents.py: subject keys come from module 08's own function, and the verify file from the pack's FHIR record."""
from __future__ import annotations
import json
import load_documents as ld
from _common import REPO_ROOT
PACK = REPO_ROOT / "journey" / "careconnect-health"
def test_every_document_is_filed_under_module_08s_subject_key():
    manifest = ld.manifest(PACK)
    subject_key = ld.module_08_function("operations", "subject_key")
    corpus = ld.load_yaml(PACK / "data" / "documents" / "documents.yaml")
    assert manifest["synthetic"] is True and len(manifest["documents"]) == len(corpus["documents"])
    for entry, doc in zip(manifest["documents"], corpus["documents"]):
        assert entry["subject_key"] == subject_key(corpus["patients"][doc["patient"]]) and entry["subject_key"].startswith("sk_")
        assert entry["doc_id"] == doc["doc_id"] and (REPO_ROOT / entry["path"]).exists() or __import__("pathlib").Path(entry["path"]).exists()
def test_the_manifest_carries_no_patient_ids():
    corpus = ld.load_yaml(PACK / "data" / "documents" / "documents.yaml")
    text = json.dumps(ld.manifest(PACK))
    assert not any(pid in text for pid in corpus["patients"].values())
def test_the_verify_input_has_the_packs_primary_and_disambiguation_factors():
    step1 = ld.load_yaml(PACK / "steps" / "1-front-door.yaml")
    for key in ("p1", "p2", "p4", "p5"):
        values = ld.verify_input(PACK, key)
        expected = step1["verification"]["primary_factors"] + step1["verification"].get("disambiguation_factors", [])
        assert sorted(values) == sorted(expected) and all(values.values())
