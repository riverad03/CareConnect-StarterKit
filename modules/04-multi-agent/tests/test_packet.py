"""Packet rules (spec 04-evidence-investigation, task 3.4; R06, T11). Fictional. Self-contained (E2)."""
from __future__ import annotations
import copy
import json
import pytest
from investigation.packet import STOP_GAPS, PacketRejected, check_packet, cited, stop_packet
LOC = {"doc": "doc_0123456789", "version": 1, "passage": "p2", "start": 20, "end": 50, "interpretation": "Confirms the condition."}
LOC2 = {"doc": "doc_abcdef0123", "version": 2, "passage": "p1", "start": 0, "end": 30, "interpretation": "Withdraws the diagnosis."}
READ = {"doc_0123456789:1:p2", "doc_abcdef0123:2:p1"}
def packet(**change):
    base = {"criterion_id": "fact_one", "assessment": "supports_true", "support": [LOC], "contradictions": [], "gaps": [],
            "stop_reason": "packet_submitted"}
    base.update(change)
    return base
def check(p, read=READ):
    return check_packet(p, "fact_one", read)
def rejected(p, code, read=READ):
    with pytest.raises(PacketRejected) as error:
        check(p, read)
    assert error.value.code == code and str(error.value) == code            # a fixed word: nothing from the packet is repeated
# ------------------------------------------------------------------ what is accepted
def test_a_supported_packet_is_accepted_unchanged():
    p = packet()
    assert check(p) == p
def test_both_directions_and_the_conflict_and_unknown_shapes_are_accepted():
    check(packet(assessment="supports_false"))
    check(packet(assessment="conflicting", support=[LOC], contradictions=[LOC2], gaps=["Which note is current?"], stop_reason="conflict"))
    check(packet(assessment="unknown", support=[], gaps=["No document mentions it."], stop_reason="no_results"))
    check(packet(assessment="unknown", support=[], gaps=["Only a suspected mention."], stop_reason="packet_submitted"))
def test_cited_lists_every_locator():
    assert cited(packet(assessment="conflicting", contradictions=[LOC2], stop_reason="conflict")) == ["doc_0123456789:1:p2", "doc_abcdef0123:2:p1"]
# ------------------------------------------------------------------ what is not (T11: no gate bypass)
def test_a_supports_packet_with_no_citation_is_rejected():
    rejected(packet(support=[]), "supports_needs_support_and_no_contradiction")
    rejected(packet(assessment="supports_false", support=[]), "supports_needs_support_and_no_contradiction")
def test_a_supports_packet_that_also_cites_a_contradiction_must_say_conflicting():
    rejected(packet(contradictions=[LOC2]), "supports_needs_support_and_no_contradiction")
@pytest.mark.parametrize("support,contra", [([], [LOC2]), ([LOC], []), ([], [])])
def test_a_conflict_needs_both_sides(support, contra):
    rejected(packet(assessment="conflicting", support=support, contradictions=contra, stop_reason="conflict"), "conflict_needs_both_sides")
def test_unknown_cites_nothing_and_names_a_gap():
    rejected(packet(assessment="unknown", support=[LOC], gaps=["x"], stop_reason="no_results"), "unknown_cites_nothing_and_names_a_gap")
    rejected(packet(assessment="unknown", support=[], gaps=[], stop_reason="no_results"), "unknown_cites_nothing_and_names_a_gap")
@pytest.mark.parametrize("assessment,stop", [("supports_true", "conflict"), ("supports_true", "no_results"), ("supports_false", "cap_tools"),
                                             ("conflicting", "packet_submitted")])
def test_the_stop_reason_has_to_fit(assessment, stop):
    p = packet(assessment=assessment, stop_reason=stop)
    if assessment == "conflicting":
        p.update(contradictions=[LOC2])
    rejected(p, "stop_reason_doesnt_fit")
def test_a_passage_that_was_not_read_can_not_be_cited():
    rejected(packet(), "cites_a_passage_that_was_not_read", read=set())
    rejected(packet(), "cites_a_passage_that_was_not_read", read={"doc_0123456789:1:p1"})          # same document, another passage
    rejected(packet(), "cites_a_passage_that_was_not_read", read={"doc_0123456789:2:p2"})          # same passage, another version
    rejected(packet(assessment="conflicting", contradictions=[LOC2], stop_reason="conflict"), "cites_a_passage_that_was_not_read",
             read={"doc_0123456789:1:p2"})                                                          # one side read, the other invented
def test_a_packet_about_another_criterion_is_rejected():
    rejected(packet(criterion_id="fact_two"), "wrong_criterion")
@pytest.mark.parametrize("change", [{"assessment": "true"}, {"stop_reason": "because"}, {"verdict": "approved"}, {"gaps": "none"}],
                         ids=["assessment", "stop_reason", "extra_field", "gaps_type"])
def test_a_malformed_packet_is_rejected(change):
    rejected(packet(**change), "invalid_shape")
def test_a_packet_with_a_model_supplied_hash_is_rejected():
    bad = copy.deepcopy(packet())
    bad["support"][0]["sha256"] = "a" * 64
    rejected(bad, "invalid_shape")
def test_bad_offsets_are_rejected():
    for start, end in ((-1, 5), (5, 5), (9, 3)):
        rejected(packet(support=[{**LOC, "start": start, "end": end}]), "bad_offsets")
# ------------------------------------------------------------------ the stop packet
@pytest.mark.parametrize("reason", sorted(STOP_GAPS))
def test_a_stopped_investigation_hands_back_unknown_in_fixed_words(reason):
    p = stop_packet("fact_one", reason)
    assert (p["assessment"], p["support"], p["contradictions"], p["stop_reason"]) == ("unknown", [], [], reason)
    assert p["gaps"] == [STOP_GAPS[reason]]
    assert check(p) == p                                                  # and it follows the rules itself
def test_no_stop_packet_can_look_like_a_negative():
    for reason in STOP_GAPS:
        assert stop_packet("fact_one", reason)["assessment"] not in ("supports_false", "supports_true")
    assert "false" not in json.dumps([stop_packet("fact_one", r) for r in STOP_GAPS]).lower().replace("supports_false", "")
