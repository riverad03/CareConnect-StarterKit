"""The provenance check (spec 04-evidence-investigation, task 3.5; T07, T08).
One test per check, then the rules about what a failure does: quarantine, reject, and never forward.
Fictional text. Self-contained (E2).
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
import pytest
from investigation.documents import MemoryPacketStore
from investigation.packet import check_packet
from investigation.provenance import validate_packet
from investigation.tools import LocalToolSet, ScopeContext, alias_for
from test_tools import ALLOWED, TASK, TEXTS, A, B, world
NOW = datetime(2025, 12, 15, tzinfo=timezone.utc)
SENTENCE = "Imaging confirms osteoarthritis of the right knee."
CORRECTION = "Imaging does not show osteoarthritis."
S1 = TEXTS["spec_v1"].index(SENTENCE)
S2 = TEXTS["spec_v2"].index(CORRECTION)
def make():
    docs, index = world()
    return docs, ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED)
def loc(doc="spec_note", version=1, passage="p2", start=S1, end=S1 + len(SENTENCE), interpretation="Confirms the condition.", task=TASK):
    return {"doc": alias_for(task, doc), "version": version, "passage": passage, "start": start, "end": end, "interpretation": interpretation}
def packet(support=None, contradictions=None, assessment=None, **change):
    support = [loc()] if support is None else support
    contradictions = contradictions or []
    base = {"criterion_id": "fact_one", "assessment": assessment or ("conflicting" if contradictions else "supports_true"),
            "support": support, "contradictions": contradictions, "gaps": [], "stop_reason": "conflict" if contradictions else "packet_submitted"}
    base.update(change)
    return base
def validate(p, docs=None, scope=None, now=NOW, freshness_days=365):
    if docs is None:
        docs, scope = make()
    return validate_packet(p, scope, docs, now=now, freshness_days=freshness_days)
def only(result):
    (c,) = result.citations
    return c.status, c.code
# ------------------------------------------------------------------ a citation that passes
def test_a_good_citation_becomes_evidence_cut_from_the_stored_text():
    docs, scope = make()
    result = validate(packet(), docs, scope)
    assert result.kind == "candidate" and result.usable and not result.quarantined
    (e,) = result.evidence
    assert e.quote == SENTENCE                                              # cut by offsets from the stored document
    assert e.passage_text == SENTENCE                                        # the whole passage (here the passage is the sentence)
    assert (e.side, e.doc_id, e.version, e.passage, e.date, e.source_type) == ("support", "spec_note", 1, "p2", "2025-09-01", "specialist_note")
    assert e.sha256 == docs.manifest(A, "spec_note", 1).sha256 and e.interpretation == "Confirms the condition."
    assert only(result) == ("valid", "ok")
def test_a_conflict_with_both_sides_valid_keeps_both_and_their_sides():
    p = packet(support=[loc()], contradictions=[loc(version=2, start=S2, end=S2 + len(CORRECTION), interpretation="Withdrawn.")])
    result = validate(p)
    assert result.kind == "candidate" and [(e.side, e.version, e.quote) for e in result.evidence] == [
        ("support", 1, SENTENCE), ("contradiction", 2, CORRECTION)]
def test_an_unknown_packet_has_no_evidence_to_check():
    result = validate(packet(support=[], assessment="unknown", gaps=["None found."], stop_reason="no_results"))
    assert (result.kind, result.citations, result.evidence, result.usable) == ("no_evidence", (), (), False)
def test_the_quote_is_what_the_document_says_not_what_the_model_claims():
    result = validate(packet(support=[loc(interpretation="The note says the patient has no knee problems at all.")]))
    assert result.evidence[0].quote == SENTENCE and "no knee problems" in result.evidence[0].interpretation   # kept apart, never mixed
# ------------------------------------------------------------------ scope failures are quarantined (T08)
@pytest.mark.parametrize("name,cite", [
    ("forged", lambda: {**loc(), "doc": "doc_0000000000"}),
    ("other_task", lambda: loc(task="tsk_" + "C" * 32)),                    # the right document named by another task
    ("other_subject", lambda: loc(doc="b_note")),                             # another patient's document
    ("disallowed_type", lambda: loc(doc="lab_one")),                           # this patient's, a type the scenario doesn't allow
    ("missing", lambda: loc(doc="no_such_document")),
])
def test_citing_what_the_task_could_not_have_read_quarantines_the_packet(name, cite):
    result = validate(packet(support=[cite()]))
    assert result.kind == "quarantined" and result.quarantined and not result.usable
    assert only(result) == ("quarantined", "inaccessible") and result.evidence == ()
def test_a_tampered_manifest_for_another_subject_is_quarantined():
    docs, scope = make()
    text, stored = docs._docs[(A, "spec_note", 1)]
    docs._docs[(A, "spec_note", 1)] = (text, {**stored, "subject_key": B})
    assert only(validate(packet(), docs, scope)) == ("quarantined", "subject_mismatch")
def test_a_quarantined_packet_is_sealed_where_the_review_side_cannot_read_it():
    packets = MemoryPacketStore()
    p = packet(support=[loc(doc="b_note")])
    packets.put(TASK, p)
    assert validate(p).quarantined
    assert packets.quarantine(TASK) and packets.get(TASK) is None
# ------------------------------------------------------------------ other failures are rejected
def test_a_version_that_does_not_exist_is_rejected():
    assert only(validate(packet(support=[loc(version=9)]))) == ("rejected", "no_such_version")
def test_a_tampered_source_type_is_rejected():
    docs, scope = make()
    text, stored = docs._docs[(A, "spec_note", 1)]
    docs._docs[(A, "spec_note", 1)] = (text, {**stored, "source_type": "lab_report"})       # the latest version still makes the document readable
    assert only(validate(packet(), docs, scope)) == ("rejected", "source_type")
def test_a_document_dated_in_the_future_is_rejected():
    assert only(validate(packet(), now=datetime(2025, 8, 15, tzinfo=timezone.utc))) == ("rejected", "date_future")      # the note is dated 2025-09-01
def test_a_document_older_than_the_window_is_rejected_and_the_edge_is_allowed():
    assert only(validate(packet(), freshness_days=30)) == ("rejected", "date_stale")        # 105 days old
    assert only(validate(packet(), freshness_days=105)) == ("valid", "ok")                  # exactly at the edge
    assert only(validate(packet(), freshness_days=104)) == ("rejected", "date_stale")
def test_stored_text_that_no_longer_matches_its_hash_is_rejected():
    docs, scope = make()
    text, stored = docs._docs[(A, "spec_note", 1)]
    docs._docs[(A, "spec_note", 1)] = (text.replace("confirms", "denies "), stored)         # same length, different words
    assert only(validate(packet(), docs, scope)) == ("rejected", "hash_mismatch")
@pytest.mark.parametrize("change", [
    {"passage": "p9"},                                                       # no such passage
    {"passage": "p1"},                                                       # right offsets, wrong passage
    {"start": S1 - 3},                                                       # starts before the passage
    {"end": S1 + len(SENTENCE) + 5},                                         # runs past it
    {"start": 0, "end": len(TEXTS["spec_v1"])},                              # spans several passages
], ids=["no_passage", "wrong_passage", "starts_early", "runs_past", "spans_passages"])
def test_offsets_that_do_not_sit_inside_the_named_passage_are_rejected(change):
    assert only(validate(packet(support=[{**loc(), **change}]))) == ("rejected", "bad_locator")
# ------------------------------------------------------------------ what a failure does
def test_one_bad_citation_spoils_the_packet_and_nothing_is_forwarded():
    good, bad = loc(), {**loc(version=2, start=S2, end=S2 + len(CORRECTION)), "start": 0, "end": 3}
    result = validate(packet(support=[good], contradictions=[bad]))
    assert result.kind == "invalid" and not result.usable and result.evidence == ()
    assert [c.status for c in result.citations] == ["valid", "rejected"]
def test_a_scope_failure_beats_an_ordinary_rejection():
    result = validate(packet(support=[{**loc(), "start": 0, "end": 3}], contradictions=[loc(doc="b_note")]))
    assert result.kind == "quarantined" and result.evidence == ()
def test_a_citation_reports_the_first_check_it_fails():
    assert only(validate(packet(support=[{**loc(), "doc": "doc_0000000000", "start": 0, "end": 3}]))) == ("quarantined", "inaccessible")
def test_the_codes_that_may_be_logged_hold_no_text():
    result = validate(packet(support=[loc(), loc(passage="p1", start=0, end=22)]))
    shown = json.dumps(result.codes())
    assert SENTENCE not in shown and "osteoarthritis" not in shown and "Orthopedic" not in shown and "Confirms" not in shown
    assert all(set(c) == {"side", "ref", "status", "code"} for c in result.codes())
# ------------------------------------------------------------------ what the tools and this check agree on
def test_whatever_the_tools_let_a_task_read_can_be_cited_and_nothing_else():
    """A passage read through the tools validates; the same passage named with another task's alias or another subject's doesn't."""
    docs, index = world()
    scope = ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED)
    tools = LocalToolSet(scope, docs, index)
    result = tools.execute("read_document_passages", {"document_alias": alias_for(TASK, "spec_note"), "version": 1, "passage_ids": ["p2"]})
    p = result["passages"][0]
    cited = {**loc(), "start": p["start"], "end": p["end"]}
    assert check_packet(packet(support=[cited]), "fact_one", {f"{result['document_alias']}:1:p2"})
    assert validate(packet(support=[cited]), docs, scope).usable
    assert validate(packet(support=[loc(doc="b_note")]), docs, scope).quarantined
