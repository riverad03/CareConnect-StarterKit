"""Document and packet stores (spec 04-evidence-investigation, task 2.3).
One set of tests, run against the in-memory stores and against S3 on a moto bucket. Self-contained (E2).
"""
from __future__ import annotations
import boto3
import pytest
from moto import mock_aws
from investigation.documents import (ImmutableVersion, MemoryDocumentStore, MemoryPacketStore, S3DocumentStore, S3PacketStore)
from investigation.ingest import DocumentManifest, IngestError, ingest
SUBJECT = "sk_" + "0123456789abcdef" * 2  # pragma: allowlist secret (a made-up subject key)
OTHER = "sk_" + "fedcba9876543210" * 2  # pragma: allowlist secret (a made-up subject key)
TASK = "tsk_" + "B" * 32
BUCKET = "investigation-test"
@pytest.fixture(params=["memory", "s3"])
def stores(request, monkeypatch):
    if request.param == "memory":
        yield MemoryDocumentStore(), MemoryPacketStore(), None
        return
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield S3DocumentStore(BUCKET, client), S3PacketStore(BUCKET, client), client
def doc(text="First paragraph.\n\nSecond \u00e9 \u81a1\u76d6 paragraph.", doc_id="note_one", version=1, subject=SUBJECT):
    return ingest(doc_id, version, subject, "progress_note", "2025-11-02", text)
# ------------------------------------------------------------------ documents
def test_a_document_round_trips_exactly(stores):
    docs, _, _ = stores
    text, manifest = doc()
    assert docs.put(text, manifest) is True
    assert docs.text(SUBJECT, "note_one", 1) == text
    assert docs.manifest(SUBJECT, "note_one", 1) == manifest
    # The stored offsets still cut the stored text at the same places (multi-byte characters included).
    stored = docs.text(SUBJECT, "note_one", 1)
    p2 = docs.manifest(SUBJECT, "note_one", 1).passage("p2")
    assert stored[p2.start:p2.end] == "Second \u00e9 \u81a1\u76d6 paragraph."
def test_putting_the_same_version_again_does_nothing(stores):
    docs, _, _ = stores
    text, manifest = doc()
    assert docs.put(text, manifest) is True
    assert docs.put(text, manifest) is False
    assert docs.versions(SUBJECT, "note_one") == [1]
def test_different_text_under_an_existing_version_is_refused(stores):
    docs, _, _ = stores
    text, manifest = doc()
    docs.put(text, manifest)
    changed_text, changed_manifest = doc(text="A different note entirely.")
    with pytest.raises(ImmutableVersion):
        docs.put(changed_text, changed_manifest)
    assert docs.text(SUBJECT, "note_one", 1) == text                     # unchanged
def test_a_correction_is_a_new_version_and_the_old_one_stays(stores):
    docs, _, _ = stores
    first, m1 = doc()
    second, m2 = doc(text="Corrected note text.", version=2)
    docs.put(first, m1)
    docs.put(second, m2)
    assert docs.versions(SUBJECT, "note_one") == [1, 2]
    assert docs.text(SUBJECT, "note_one", 1) == first and docs.text(SUBJECT, "note_one", 2) == second
def test_a_manifest_that_does_not_match_its_text_is_refused(stores):
    docs, _, _ = stores
    text, manifest = doc()
    forged = DocumentManifest.from_dict({**manifest.to_dict(), "sha256": "0" * 64})
    with pytest.raises(IngestError, match="doesn't match"):
        docs.put(text, forged)
    with pytest.raises(IngestError, match="doesn't match"):
        docs.put(text + " extra", manifest)
    assert docs.manifest(SUBJECT, "note_one", 1) is None                 # nothing was written
def test_documents_are_read_by_subject_only(stores):
    docs, _, _ = stores
    text, manifest = doc()
    docs.put(text, manifest)
    other_text, other_manifest = doc(text="Someone else's note.", subject=OTHER)
    docs.put(other_text, other_manifest)                                  # the same doc_id and version, another subject
    assert docs.text(SUBJECT, "note_one", 1) == text and docs.text(OTHER, "note_one", 1) == other_text
    assert docs.documents(SUBJECT) == [("note_one", 1)] and docs.documents(OTHER) == [("note_one", 1)]
    assert docs.documents("sk_" + "1" * 32) == []
    assert docs.text("sk_" + "1" * 32, "note_one", 1) is None
def test_missing_things_are_none_not_errors(stores):
    docs, _, _ = stores
    assert docs.manifest(SUBJECT, "nothing", 1) is None and docs.text(SUBJECT, "nothing", 1) is None
    assert docs.versions(SUBJECT, "nothing") == [] and docs.documents(SUBJECT) == []
def test_listing_returns_every_document_and_version(stores):
    docs, _, _ = stores
    for doc_id, version in (("note_b", 1), ("note_a", 2), ("note_a", 1)):
        text, manifest = doc(text=f"{doc_id} v{version}", doc_id=doc_id, version=version)
        docs.put(text, manifest)
    assert docs.documents(SUBJECT) == [("note_a", 1), ("note_a", 2), ("note_b", 1)]
# ------------------------------------------------------------------ packets (protected)
def test_a_packet_round_trips_and_can_be_deleted(stores):
    _, packets, _ = stores
    packet = {"criterion_id": "fact_one", "quote": "some protected text \u00e9", "stop_reason": "packet_submitted"}
    assert packets.get(TASK) is None
    packets.put(TASK, packet)
    assert packets.get(TASK) == packet
    packets.delete(TASK)
    assert packets.get(TASK) is None
    packets.delete(TASK)                                                  # deleting twice is fine
@pytest.mark.parametrize("bad", ["", "demo-task-01", "tsk_short", "../tsk_" + "B" * 32, None])
def test_a_packet_key_must_be_a_task_id(stores, bad):
    _, packets, _ = stores
    for call in (lambda: packets.put(bad, {}), lambda: packets.get(bad), lambda: packets.delete(bad)):
        with pytest.raises(ValueError):
            call()
def test_a_trace_round_trips_and_goes_with_the_packet_when_deleted(stores):
    _, packets, _ = stores
    trace = [{"tool": "search_patient_documents", "outcome": "ok", "results": 1, "passages": ["doc_0123456789:1:p2"], "query_chars": 9}]
    assert packets.get_trace(TASK) is None
    packets.put_trace(TASK, trace)
    packets.put(TASK, {"quote": "protected"})
    assert packets.get_trace(TASK) == trace
    packets.delete(TASK)
    assert packets.get(TASK) is None and packets.get_trace(TASK) is None
def test_a_trace_key_must_be_a_task_id(stores):
    _, packets, _ = stores
    for call in (lambda: packets.put_trace("../x", []), lambda: packets.get_trace("demo-task-01")):
        with pytest.raises(ValueError):
            call()
def test_records_round_trip_by_kind_and_go_when_the_task_is_deleted(stores):
    _, packets, _ = stores
    for kind in ("evidence", "review", "result"):
        assert packets.get_record(kind, TASK) is None
        packets.put_record(kind, TASK, {"kind": kind, "text": "protected \u00e9"})
    assert [packets.get_record(k, TASK)["kind"] for k in ("evidence", "review", "result")] == ["evidence", "review", "result"]
    packets.delete(TASK)
    assert [packets.get_record(k, TASK) for k in ("evidence", "review", "result")] == [None, None, None]
@pytest.mark.parametrize("kind", ["", "packet", "../x", "Evidence", None])
def test_a_record_kind_is_one_of_three(stores, kind):
    _, packets, _ = stores
    for call in (lambda: packets.put_record(kind, TASK, {}), lambda: packets.get_record(kind, TASK)):
        with pytest.raises(ValueError):
            call()
def test_s3_keeps_documents_and_packets_under_separate_prefixes():
    with mock_aws():
        import os
        os.environ.update(AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", AWS_DEFAULT_REGION="us-east-1")
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        text, manifest = doc()
        S3DocumentStore(BUCKET, client).put(text, manifest)
        S3PacketStore(BUCKET, client).put(TASK, {"quote": "protected"})
        keys = sorted(o["Key"] for o in client.list_objects_v2(Bucket=BUCKET)["Contents"])
        assert keys == [f"documents/{SUBJECT}/note_one/v1/manifest.json", f"documents/{SUBJECT}/note_one/v1/text.txt", f"packets/{TASK}.json"]
        body = client.get_object(Bucket=BUCKET, Key=f"documents/{SUBJECT}/note_one/v1/manifest.json")["Body"].read().decode()
        assert "paragraph" not in body                                    # the manifest never holds text
def test_a_quarantined_packet_is_no_longer_where_the_review_side_reads(stores):
    _, packets, _ = stores
    packet = {"quote": "protected \u00e9"}
    assert packets.quarantine(TASK) is False and packets.get_quarantined(TASK) is None         # nothing to seal
    packets.put(TASK, packet)
    assert packets.quarantine(TASK) is True
    assert packets.get(TASK) is None and packets.get_quarantined(TASK) == packet               # sealed, not deleted: kept for an operator
    assert packets.quarantine(TASK) is False
