"""Which call the step 5 sandbox test checks (pure, unit-tested in tests/test_call_selection.py)."""

from __future__ import annotations


def pick_call(ended: list[dict], analyzed: list[dict]) -> str | None:
    """The latest CallEnded conversation that has analyzed utterances, or None.

    `ended` are the analyzer's "call" log records, `analyzed` its "utterance" records. Latest is
    by `_ts` (the log event time) when present, else by list order. Calls without analyzed
    utterances (a test call nobody spoke on, a call from another queue) are passed over.
    """
    with_utterances = {r.get("conversation_id") for r in analyzed if r.get("outcome") == "analyzed"}
    candidates = [(r.get("_ts", 0), i, r["conversation_id"]) for i, r in enumerate(ended)
                  if r.get("conversation_id") in with_utterances]
    return max(candidates)[2] if candidates else None
