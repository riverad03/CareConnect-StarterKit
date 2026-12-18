"""The document loader (spec task 5.9): synthetic only, idempotent, immutable versions, counts only."""
from __future__ import annotations
import json
import pytest
from investigation import doc_loader
from investigation.documents import ImmutableVersion, MemoryDocumentStore
from investigation.index import MemoryPassageIndex
from test_tools import A, B
TEXT = "Referral to orthopedics.\n\nPlease evaluate the right knee."
def write(tmp_path, entries, synthetic=True):
    for i, e in enumerate(entries):
        (tmp_path / f"d{i}.txt").write_text(e.pop("text", TEXT), encoding="utf-8")
        e.setdefault("path", f"d{i}.txt")
    manifest = {"documents": entries, **({"synthetic": True} if synthetic else {})}
    (tmp_path / "m.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp_path / "m.json", manifest
def entry(**over):
    return {"subject_key": A, "doc_id": "referral_one", "version": 1, "source_type": "referral", "date": "2026-08-01", "references": [], **over}
def test_loads_documents_into_the_store_and_the_index(tmp_path):
    docs, index = MemoryDocumentStore(), MemoryPassageIndex()
    _, manifest = write(tmp_path, [entry(), entry(subject_key=B, doc_id="note_b")])
    counts = doc_loader.load(manifest, docs, index, tmp_path)
    assert counts == {"stored": 2, "unchanged": 0, "passages": counts["passages"], "subjects": 2} and counts["passages"] >= 2
    assert docs.versions(A, "referral_one") == [1] and docs.versions(B, "note_b") == [1]
def test_loading_again_changes_nothing(tmp_path):
    docs, index = MemoryDocumentStore(), MemoryPassageIndex()
    _, manifest = write(tmp_path, [entry()])
    doc_loader.load(manifest, docs, index, tmp_path)
    assert doc_loader.load(manifest, docs, index, tmp_path)["unchanged"] == 1
def test_a_changed_text_for_the_same_version_is_refused(tmp_path):
    docs, index = MemoryDocumentStore(), MemoryPassageIndex()
    _, manifest = write(tmp_path, [entry()])
    doc_loader.load(manifest, docs, index, tmp_path)
    (tmp_path / "d0.txt").write_text("Something else entirely.", encoding="utf-8")
    with pytest.raises(ImmutableVersion):
        doc_loader.load(manifest, docs, index, tmp_path)
def test_a_manifest_that_is_not_marked_synthetic_is_refused_before_anything_is_stored(tmp_path):
    docs, index = MemoryDocumentStore(), MemoryPassageIndex()
    _, manifest = write(tmp_path, [entry()], synthetic=False)
    with pytest.raises(ValueError, match="synthetic"):
        doc_loader.load(manifest, docs, index, tmp_path)
    assert docs.versions(A, "referral_one") == []
def test_the_cli_prints_counts_only_and_stops_when_not_deployed(tmp_path):
    path, _ = write(tmp_path, [entry(text="Imaging confirms osteoarthritis of the right knee.")])
    lines, docs, index = [], MemoryDocumentStore(), MemoryPassageIndex()
    code = doc_loader.main(["--manifest", str(path)], out=lines.append, outputs=lambda: {"investigation_bucket": "b", "investigation_table": "t"},
                           stores=lambda b, t, r: (docs, index))
    assert code == 0 and lines[-1].startswith("documents: 1 stored") and "Imaging" not in " ".join(lines)
    lines.clear()
    assert doc_loader.main(["--manifest", str(path)], out=lines.append, outputs=lambda: {"investigation_bucket": "-", "investigation_table": "-"},
                           stores=lambda b, t, r: (docs, index)) == 2
