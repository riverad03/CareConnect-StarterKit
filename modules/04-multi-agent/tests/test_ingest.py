"""Ingest (spec 04-evidence-investigation, task 2.2): canonical text, hash, passages, offsets.
Everything here is fictional text. Self-contained (E2).
"""
from __future__ import annotations
import hashlib
import json
import unicodedata
from pathlib import Path
import pytest
from careconnect_lib.contracts import InvalidInput
from investigation import ingest as ing
from investigation.ingest import DocumentManifest, IngestError, Passage
SUBJECT = "sk_" + "0123456789abcdef" * 2  # pragma: allowlist secret (a made-up subject key)
SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"
def make(raw, **overrides):
    args = {"doc_id": "note_one", "version": 1, "subject_key": SUBJECT, "source_type": "progress_note", "date": "2025-11-02",
            "references": ()}
    unknown = set(overrides) - set(args)
    assert not unknown, f"make() was given an argument it doesn't pass on: {unknown}"      # a helper must not drop arguments silently
    args.update(overrides)
    return ing.ingest(args["doc_id"], args["version"], args["subject_key"], args["source_type"], args["date"], raw,
                      references=args["references"])
# ------------------------------------------------------------------ canonical text
def test_line_endings_become_newlines():
    assert ing.canonicalize("one\r\ntwo\rthree\n") == "one\ntwo\nthree\n"
def test_a_byte_order_mark_is_dropped():
    assert ing.canonicalize("\ufeffhello") == "hello"
def test_unicode_is_normalized_so_offsets_mean_one_thing():
    decomposed = "cafe\u0301"                      # e + combining accent
    assert ing.canonicalize(decomposed) == unicodedata.normalize("NFC", decomposed) == "caf\u00e9"
    assert len(ing.canonicalize(decomposed)) == 4
def test_bytes_must_be_utf8():
    assert ing.canonicalize("caf\u00e9".encode("utf-8")) == "caf\u00e9"
    with pytest.raises(IngestError, match="UTF-8"):
        ing.canonicalize(b"\xff\xfe\x00bad")
@pytest.mark.parametrize("bad", ["a\x00b", "a\x1bb", "a\x7fb", "a\x85b"])
def test_control_characters_are_refused(bad):
    with pytest.raises(IngestError, match="control"):
        ing.canonicalize(bad)
def test_tabs_and_newlines_are_fine():
    assert ing.canonicalize("a\tb\nc") == "a\tb\nc"
@pytest.mark.parametrize("empty", ["", "   ", "\n\n \t\n"])
def test_an_empty_document_is_refused(empty):
    with pytest.raises(IngestError, match="empty"):
        ing.canonicalize(empty)
def test_a_very_long_document_is_refused():
    with pytest.raises(IngestError, match="longer"):
        ing.canonicalize("x" * (ing.MAX_CHARS + 1))
    assert len(ing.canonicalize("x" * ing.MAX_CHARS)) == ing.MAX_CHARS
# ------------------------------------------------------------------ passages
def spans(text):
    return [(p.id, text[p.start:p.end]) for p in ing.split_passages(text)]
def test_paragraphs_become_passages_in_order():
    text = "First paragraph.\n\nSecond one,\nover two lines.\n\n\n\nThird."
    assert spans(text) == [("p1", "First paragraph."), ("p2", "Second one,\nover two lines."), ("p3", "Third.")]
def test_trailing_spaces_do_not_merge_paragraphs():
    text = "First.   \n\nSecond.\t\n \nThird."
    assert [t for _, t in spans(text)] == ["First.", "Second.", "Third."]
def test_leading_and_trailing_blank_space_is_not_part_of_a_passage():
    assert spans("\n\n  Only one.  \n\n") == [("p1", "Only one.")]
def test_a_blank_line_with_spaces_still_separates():
    assert [t for _, t in spans("A.\n  \t \nB.")] == ["A.", "B."]
def test_passages_never_overlap_and_stay_inside_the_text():
    text = "A.\n\nB.\n\nC."
    previous = 0
    for p in ing.split_passages(text):
        assert previous <= p.start < p.end <= len(text)
        previous = p.end
def test_too_many_passages_are_refused():
    with pytest.raises(IngestError, match="passages"):
        ing.split_passages("\n\n".join(["x"] * (ing.MAX_PASSAGES + 1)))
def reference_passages(text):
    """A plain, slow version of the rule: split on blank lines, trim, drop empties. Spans found by walking the text."""
    import re
    out, cursor = [], 0
    for chunk in re.split(r"\n[ \t]*\n", text):
        stripped = chunk.strip()
        if stripped:
            start = text.index(stripped, cursor)
            out.append((start, start + len(stripped)))
            cursor = start + len(stripped)
    return out
def test_passage_splitting_matches_a_simple_reference_on_random_text():
    import random
    rng = random.Random(20261217)                    # fixed seed: the same cases every run
    pieces = ["a", "b", "word", "x y", "\u00e9", "\u81a1", " ", "  ", "\t", "\n", "\n", "\n\n", " \n", "\n \n", "."]
    for _ in range(400):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(1, 40)))
        if not text.strip():
            continue
        assert [(p.start, p.end) for p in ing.split_passages(text)] == reference_passages(text), repr(text)
# ------------------------------------------------------------------ offsets count characters, not bytes
def test_offsets_are_decoded_characters_not_bytes():
    text = "Caf\u00e9 \u81a1\u76d6 \U0001f9b4 end.\n\nSecond \u00fc."
    canonical, manifest = make(text)
    assert len(canonical.encode("utf-8")) > len(canonical)            # bytes and characters differ here
    p1 = manifest.passage("p1")
    assert canonical[p1.start:p1.end] == "Caf\u00e9 \u81a1\u76d6 \U0001f9b4 end."
    start = canonical.index("\u81a1\u76d6")
    assert start == 5 and canonical[start:start + 2] == "\u81a1\u76d6"   # character 5, though it is byte 6
    p2 = manifest.passage("p2")
    assert canonical[p2.start:p2.end] == "Second \u00fc."
def test_intervals_are_half_open():
    canonical, manifest = make("abcdef")
    p = manifest.passage("p1")
    assert (p.start, p.end) == (0, 6)
    assert canonical[2:4] == "cd"                                       # start in, end out
    assert ing.locator_ok(manifest, "p1", 2, 4)
@pytest.mark.parametrize("start,end,ok", [(0, 6, True), (0, 1, True), (5, 6, True), (2, 2, False), (4, 2, False), (-1, 3, False),
                                          (0, 7, False), (6, 7, False), (3, 3, False)])
def test_locator_must_be_a_non_empty_interval_inside_the_passage(start, end, ok):
    _, manifest = make("abcdef")
    assert ing.locator_ok(manifest, "p1", start, end) is ok
def test_a_locator_can_not_cross_into_another_passage():
    _, manifest = make("First.\n\nSecond.")
    p1, p2 = manifest.passage("p1"), manifest.passage("p2")
    assert ing.locator_ok(manifest, "p1", p1.start, p1.end) and ing.locator_ok(manifest, "p2", p2.start, p2.end)
    assert not ing.locator_ok(manifest, "p1", p1.start, p2.end)         # spans both
    assert not ing.locator_ok(manifest, "p1", p2.start, p2.end)         # right offsets, wrong passage
    assert not ing.locator_ok(manifest, "p9", 0, 1)
@pytest.mark.parametrize("start,end", [(True, 3), (0, True), (0.0, 3), (0, 3.0), ("0", 3), (None, 3)])
def test_locator_offsets_must_be_real_integers(start, end):
    _, manifest = make("abcdef")
    assert ing.locator_ok(manifest, "p1", start, end) is False
# ------------------------------------------------------------------ the hash
def test_the_hash_is_of_the_canonical_text_as_utf8():
    canonical, manifest = make("caf\u00e9\r\nnext")
    assert manifest.sha256 == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert manifest.length == len(canonical)
def test_equivalent_spellings_give_the_same_hash():
    assert make("caf\u00e9\nx")[1].sha256 == make("cafe\u0301\r\nx")[1].sha256
def test_different_text_gives_a_different_hash():
    assert make("one")[1].sha256 != make("two")[1].sha256
def test_ingest_takes_no_hash_or_offsets_from_the_caller():
    import inspect
    assert list(inspect.signature(ing.ingest).parameters) == ["doc_id", "version", "subject_key", "source_type", "date", "raw", "references"]
# ------------------------------------------------------------------ arguments
@pytest.mark.parametrize("field,value", [("doc_id", "Note One"), ("doc_id", ""), ("doc_id", "1note"), ("subject_key", "p-001"),
                                         ("subject_key", "sk_short"), ("subject_key", ""), ("source_type", "Note"), ("source_type", ""),
                                         ("version", 0), ("version", -1), ("version", True), ("version", 1.5), ("version", "1"),
                                         ("date", "2025-13-01"), ("date", "2025-02-30"), ("date", "11/02/2025")])
def test_bad_arguments_are_refused(field, value):
    with pytest.raises((IngestError, ValueError)):
        make("some text", **{field: value})
def test_errors_never_repeat_the_document():
    private_text = "Patient says something private\x00 here"
    with pytest.raises(IngestError) as error:
        make(private_text)
    assert "private" not in str(error.value)
# ------------------------------------------------------------------ the manifest
def test_manifest_round_trips_through_json():
    _, manifest = make("One.\n\nTwo \u00e9.")
    again = DocumentManifest.from_dict(json.loads(json.dumps(manifest.to_dict())))
    assert again == manifest
def test_manifest_holds_no_document_text():
    _, manifest = make("A very specific sentence.")
    assert "specific" not in json.dumps(manifest.to_dict())
def test_the_valid_example_loads():
    DocumentManifest.from_dict(json.loads((SCHEMAS / "examples" / "document_manifest.ok.json").read_text(encoding="utf-8")))
def base():
    return make("First.\n\nSecond.")[1].to_dict()
@pytest.mark.parametrize("change", [
    lambda d: d.update(version=0),
    lambda d: d.update(length=0),
    lambda d: d.update(date="2025-02-30"),
    lambda d: d["passages"].__setitem__(0, {"id": "p1", "start": 3, "end": 3}),        # empty
    lambda d: d["passages"].__setitem__(0, {"id": "p1", "start": 4, "end": 2}),        # backwards
    lambda d: d["passages"].__setitem__(1, {"id": "p2", "start": 4, "end": 99}),       # past the text
    lambda d: d["passages"].__setitem__(1, {"id": "p2", "start": 2, "end": 8}),        # overlaps p1
    lambda d: d["passages"].reverse(),                                                  # out of order
    lambda d: d.update(subject_key="p-001"),
    lambda d: d.update(text="First."),
], ids=["version0", "length0", "date", "empty_passage", "backwards", "past_end", "overlap", "order", "raw_subject", "text_field"])
def test_a_bad_manifest_is_refused(change):
    data = base()
    change(data)
    with pytest.raises((IngestError, InvalidInput)):
        DocumentManifest.from_dict(data)
# ------------------------------------------------------------------ references
def test_references_are_kept_in_the_manifest_and_round_trip():
    _, manifest = make("See the specialist note.", references=["note_two", "note_three"])
    assert manifest.references == ("note_two", "note_three")
    assert DocumentManifest.from_dict(json.loads(json.dumps(manifest.to_dict()))).references == ("note_two", "note_three")
def test_a_manifest_without_references_still_loads():
    data = make("Plain note.")[1].to_dict()
    del data["references"]
    assert DocumentManifest.from_dict(data).references == ()
@pytest.mark.parametrize("bad", [["Note Two"], ["note_two", "note_two"], ["note_one"], [7], ["../x"]])
def test_bad_references_are_refused(bad):
    with pytest.raises((IngestError, InvalidInput)):
        make("A note.", references=bad)
