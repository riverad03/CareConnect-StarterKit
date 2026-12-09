"""Unit tests for the step 5 sandbox test's call selection (tests/sandbox/calls.py). No AWS."""

from __future__ import annotations

from sandbox.calls import pick_call


def utt(conv, outcome="analyzed"):
    return {"conversation_id": conv, "outcome": outcome}


def test_the_call_with_analyzed_utterances_is_picked():
    ended = [{"conversation_id": "a", "_ts": 1}, {"conversation_id": "b", "_ts": 2}]
    assert pick_call(ended, [utt("a", "ignored"), utt("b")]) == "b"
    # also when the call without utterances ended last
    assert pick_call(list(reversed(ended)), [utt("a", "ignored"), utt("b")]) == "b"


def test_no_call_has_analyzed_utterances():
    assert pick_call([{"conversation_id": "a"}], [utt("a", "skipped"), utt("other")]) is None
    assert pick_call([], [utt("a")]) is None


def test_latest_wins_among_good_calls():
    ended = [{"conversation_id": "late", "_ts": 20}, {"conversation_id": "early", "_ts": 10}]
    assert pick_call(ended, [utt("early"), utt("late")]) == "late"
