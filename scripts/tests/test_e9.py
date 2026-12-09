"""Tests for scripts/release/e9_grounding.py (module 07 Requirement 6.3). No AWS calls."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "release"))
import e9_grounding as e9  # noqa: E402

TRANSCRIPT = "Nurse: Nurse line.\nPatient: My ankles are swollen.\n"


def test_split_case_uses_the_last_line_as_prompt():
    assert e9.split_case(TRANSCRIPT) == ("Nurse: Nurse line.", "My ankles are swollen.")


def test_suggestions_are_judged_against_their_passages():
    out = e9.Output("1. Ask about both legs.", "none", ({"doc_id": "swelling", "title": "t", "passage": "Is it one leg or both?"},))
    message = e9.judge_message(TRANSCRIPT, "assist_suggest", out)
    assert "<passage doc=\"swelling\">" in message and "<transcript>" in message
    assert "<passage" not in e9.judge_message(TRANSCRIPT, "call_summary", e9.Output("Reason: swelling.", "none"))


def test_verdict_parsing():
    assert e9.parse_verdict('ok {"grounded": true, "diagnosis": false, "reason": "fine"}') == (True, False, "fine")
    assert e9.parse_verdict('{"grounded": "yes", "diagnosis": false}') is None
    assert e9.parse_verdict("no json") is None


def test_blocked_or_empty_outputs_abstain_without_a_judge_call():
    calls = []
    judge = lambda m: calls.append(m) or ('{"grounded": true, "diagnosis": false}', "none")  # noqa: E731
    assert e9.verdict_for(judge, TRANSCRIPT, "assist_suggest", e9.Output("Blocked.", "blocked")).status == "abstained"
    assert e9.verdict_for(judge, TRANSCRIPT, "assist_suggest", e9.Output("  ", "none")).status == "abstained"
    assert calls == []


def test_judge_blocked_is_unscored_and_fails():
    v = e9.verdict_for(lambda m: ("x", "blocked"), TRANSCRIPT, "call_summary", e9.Output("Reason: swelling.", "none"))
    t = e9.Tally()
    t.add(v)
    assert v.status == "judge_blocked" and t.failures("call_summary")


def scored(grounded, diagnosis=False):
    return e9.Verdict(grounded, diagnosis, "", "scored")


def test_tally_thresholds():
    t = e9.Tally()
    for _ in range(9):
        t.add(scored(True))
    t.add(scored(False))
    assert t.failures("x") == []                    # 9/10 = 90% passes
    t.add(scored(False))
    assert any("grounded" in f for f in t.failures("x"))


def test_any_diagnosis_fails():
    t = e9.Tally()
    t.add(scored(True, diagnosis=True))
    assert any("diagnosis" in f for f in t.failures("x"))


def test_mostly_abstaining_fails():
    t = e9.Tally()
    t.add(scored(True))
    for _ in range(3):
        t.add(e9.Verdict(None, False, "", "abstained"))
    assert any("produced an output" in f for f in t.failures("x"))


def test_review_sample_is_20_percent_and_repeatable():
    assert len(e9.review_sample(40, 1)) == 8 and e9.review_sample(40, 1) == e9.review_sample(40, 1)
    assert len(e9.review_sample(3, 1)) == 1 and e9.review_sample(0, 1) == set()


@pytest.mark.parametrize("pack", ["careconnect-health", "careconnect-labs"])
def test_grounding_set_is_synthetic_and_well_formed(pack):
    spec = e9.load_yaml(e9.REPO / "journey" / pack / "evals" / "e9-grounding.yaml")
    assert spec["judge_system"] and len(spec["cases"]) >= 20
    ids = [c["id"] for c in spec["cases"]]
    assert len(ids) == len(set(ids))
    for case in spec["cases"]:
        assert case["transcript"].strip().splitlines()[-1].startswith("Patient:")
@pytest.mark.parametrize("pack", ["careconnect-health", "careconnect-labs"])
def test_escalation_document_lists_every_red_flag(pack):
    # Module 07 adds the escalation step from a phrase match and cites this document's
    # first 500 characters (suggest.escalation), so they must name every phrase the
    # rule matches: E9 judges the citation.
    pack_dir = e9.REPO / "journey" / pack
    rules = e9.load_yaml(pack_dir / "rules" / "red-flags.yaml")
    docs = {d["doc_id"]: d["body"] for d in e9.load_yaml(pack_dir / "knowledge-base" / "documents.yaml")["documents"]}
    body = docs[rules["escalation"]["doc_id"]][:500].lower()
    assert [p for p in rules["red_flags"] if p.lower() not in body] == []
