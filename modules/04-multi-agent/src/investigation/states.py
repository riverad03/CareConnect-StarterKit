"""The task states and the moves between them (design section 4).
    RECEIVED -> CHECKED -> DECIDED                       the facts were enough
    CHECKED -> QUEUED -> INVESTIGATING -> VALIDATING -> VERIFYING -> REVIEW_PENDING -> RECHECKING -> DECIDED
    VALIDATING -> REVIEW_PENDING                         an unknown result (nothing found) goes to a person, with no evidence
    plus NEEDS_INFO, UNRESOLVED, FAILED, EXPIRED         ends that are not an answer
Only DECIDED is a final answer. Every other end leaves the patient's question open.
"""
from __future__ import annotations
STATES = ("RECEIVED", "CHECKED", "QUEUED", "INVESTIGATING", "VALIDATING", "VERIFYING", "REVIEW_PENDING",
          "RECHECKING", "DECIDED", "NEEDS_INFO", "UNRESOLVED", "FAILED", "EXPIRED")
# Ends: nothing moves a task out of these.
TERMINAL = frozenset({"DECIDED", "NEEDS_INFO", "UNRESOLVED", "FAILED", "EXPIRED"})
# Ends that are not an answer. They free the idempotency key, so the question can be asked again.
OPEN_ENDS = frozenset({"NEEDS_INFO", "UNRESOLVED", "FAILED", "EXPIRED"})
TRANSITIONS: dict[str, frozenset[str]] = {
    "RECEIVED": frozenset({"CHECKED", "FAILED"}),
    "CHECKED": frozenset({"DECIDED", "QUEUED", "REVIEW_PENDING", "FAILED"}),   # REVIEW_PENDING: conflicting facts
    "QUEUED": frozenset({"INVESTIGATING", "FAILED", "EXPIRED"}),
    "INVESTIGATING": frozenset({"VALIDATING", "UNRESOLVED", "FAILED"}),
    "VALIDATING": frozenset({"VERIFYING", "REVIEW_PENDING", "UNRESOLVED", "FAILED"}),   # REVIEW_PENDING: an unknown result goes to a person
    "VERIFYING": frozenset({"REVIEW_PENDING", "FAILED"}),
    "REVIEW_PENDING": frozenset({"RECHECKING", "NEEDS_INFO", "UNRESOLVED", "EXPIRED", "FAILED"}),
    "RECHECKING": frozenset({"DECIDED", "REVIEW_PENDING", "UNRESOLVED", "FAILED"}),   # REVIEW_PENDING: stale review invalidated
    "DECIDED": frozenset(), "NEEDS_INFO": frozenset(), "UNRESOLVED": frozenset(), "FAILED": frozenset(), "EXPIRED": frozenset(),
}
def allowed(from_state: str, to_state: str) -> bool:
    return to_state in TRANSITIONS.get(from_state, frozenset())
