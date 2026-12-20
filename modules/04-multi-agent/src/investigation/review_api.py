"""The review API: what a nurse can see and do, and how it is guarded.
Three calls: list what is assigned to me, view one review, decide one review. The same checks run on every call, in
this order, and any failure ends the call with a short fixed code and no content:
    1. who: the caller's access token is resolved by Genesys Cloud (roles.py). No token, a bad one, or a lookup that
       fails is "unauthenticated".
    2. role: the caller must hold the reviewer role. Otherwise "forbidden".
    3. assignment: the review must be assigned to this caller. Anything else (not theirs, not there) is "not_found",
       the same answer, so a caller learns nothing about tasks that aren't theirs.
    4. the decision's own rules (decide only): the schema, a rationale with accept_value, a value only with accept_value.
    5. state: the task must be waiting for review and the review must be pending and not past its time limit.
    6. version: the decision applies to the review version the reviewer was shown (the store enforces it atomically).
A handle (a task ID) alone gets nothing: it never replaces steps 1 to 3. A model can't call this API.
Document text appears in a response only after steps 1 to 3 passed on that same call.
Everything is recorded by ID: who, which task, what, and the outcome. The reviewer's rationale and the evidence text
stay in protected storage and never in a log or an audit entry. A decision stores a fact value only for accept_value.
A review for an unknown result (nothing found) has no evidence: the view says so ("no document evidence found") and lists what was
searched by tool name and count. A person may still accept a value; the decision, its audit entry and the stored result then carry
`accepted_without_document_evidence`, so no one can mistake it for a finding that rests on a document.
Nothing here decides anything itself: it records a person's decision, and `after_decision` hands the task on to the
recheck.
"""
from __future__ import annotations
import re
from datetime import datetime
from typing import Any, Callable, Optional, Protocol
from careconnect_lib import logs
from careconnect_lib.contracts import InvalidInput, validate
from . import observability  # noqa: F401  (registers the investigation log fields)
from .documents import PacketStore
from .reviews import ReviewStore, StaleReview, check_decision
UNKNOWN = "unknown"                                    # the candidate of a review that has no evidence (pipeline.UNKNOWN)
NO_DOCUMENT_EVIDENCE = "accepted_without_document_evidence"
NO_EVIDENCE_NOTICE = "no document evidence found"
from .roles import AuthError, RoleLookup
from .schemas import schema
from .store import TaskStore, epoch
_TASK_ID = re.compile(r"^tsk_[A-Za-z0-9_-]{32}$")
class ReviewDenied(Exception):
    """The call was refused. `code` is one of unauthenticated, forbidden, not_found, invalid_decision, wrong_state, expired, stale_review."""
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
class AuditSink(Protocol):
    def record(self, entry: dict) -> None: ...
class MemoryAudit:
    def __init__(self) -> None:
        self.entries: list[dict] = []
    def record(self, entry: dict) -> None:
        self.entries.append(dict(entry))
class LogAudit:
    """Audit entries as log lines: IDs and outcomes only (the logger drops anything else)."""
    def record(self, entry: dict) -> None:
        logs.info("review_access", task_id=entry.get("task_id"), action=entry["action"], reviewer_id=entry.get("reviewer_id"),
                  outcome=entry["outcome"], reason_code=entry.get("code"), review_version=entry.get("review_version"),
                  accepted_without_document_evidence=entry.get(NO_DOCUMENT_EVIDENCE))
def task_ref(task_id: str) -> str:
    """A masked reference for display: enough to tell tasks apart, not enough to use as a handle."""
    return task_id[:8] + "…" + task_id[-4:]
class ReviewApi:
    def __init__(self, *, reviews: ReviewStore, tasks: TaskStore, packets: PacketStore, roles: RoleLookup, reviewer_role: str, ai_label: str,
                 clock: Callable[[], datetime], audit: Optional[AuditSink] = None, after_decision: Optional[Callable[[str], Any]] = None):
        self.reviews, self.tasks, self.packets, self.roles = reviews, tasks, packets, roles
        self.reviewer_role, self.ai_label, self.clock = reviewer_role, ai_label, clock
        self.audit = audit or LogAudit()
        self.after_decision = after_decision or (lambda task_id: None)
    # ------------------------------------------------------------------ the guards
    def _deny(self, code: str, action: str, task_id: Optional[str] = None, reviewer_id: Optional[str] = None) -> ReviewDenied:
        known = task_id if isinstance(task_id, str) and _TASK_ID.match(task_id) else None      # never log what a caller made up
        self.audit.record({"action": action, "outcome": "denied", "code": code, "task_id": known, "reviewer_id": reviewer_id})
        return ReviewDenied(code)
    def _reviewer(self, token: str, action: str, task_id: Optional[str] = None):
        try:
            identity = self.roles.resolve(token)
        except AuthError:
            raise self._deny("unauthenticated", action, task_id) from None
        if self.reviewer_role not in identity.roles:
            raise self._deny("forbidden", action, task_id, identity.user_id)
        return identity
    def _own(self, identity, task_id: Any, action: str):
        review = self.reviews.get(task_id) if isinstance(task_id, str) and _TASK_ID.match(task_id) else None
        if review is None or review.assigned_to != identity.user_id:
            raise self._deny("not_found", action, task_id, identity.user_id)
        return review
    # ------------------------------------------------------------------ the calls
    def list_assigned(self, token: str) -> list[dict]:
        identity = self._reviewer(token, "list")
        found = []
        for review in self.reviews.list_assigned(identity.user_id):
            task = self.tasks.get(review.task_id)
            if task is not None and task.state == "REVIEW_PENDING":
                found.append({"task_ref": task_ref(review.task_id), "task_id": review.task_id, "criterion_id": review.criterion_id,
                              "candidate": review.candidate, "review_version": review.version, "verifier_status": review.verifier_status,
                              "expires_at": review.expires_at})
        self.audit.record({"action": "list", "outcome": "ok", "reviewer_id": identity.user_id})
        return found
    def view(self, token: str, task_id: str) -> dict:
        identity = self._reviewer(token, "view", task_id)
        review = self._own(identity, task_id, "view")
        task = self.tasks.get(task_id)
        if task is None or task.state != "REVIEW_PENDING" or review.status != "pending":
            raise self._deny("wrong_state", "view", task_id, identity.user_id)
        snapshot = self.packets.get_record("evidence", task_id)
        if snapshot is None:
            raise self._deny("wrong_state", "view", task_id, identity.user_id)
        response = {"task_ref": task_ref(task_id), "criterion_id": review.criterion_id, "policy_version": review.policy_version,
                    "candidate": review.candidate, "review_version": review.version, "evidence": snapshot["evidence"], "gaps": snapshot["gaps"],
                    "verifier": snapshot["verifier"], "ai_label": self.ai_label}
        if review.candidate == UNKNOWN:
            response["notice"] = NO_EVIDENCE_NOTICE
            response["searched"] = snapshot.get("searched") or []
        withheld = sorted({ref for e in (self.packets.get_trace(task_id) or []) for ref in e.get("withheld") or []})
        if withheld:
            response["withheld"] = withheld       # passage references only: the investigator never saw them, a person may want to
        validate(schema("review_view"), response)
        self.audit.record({"action": "view", "outcome": "ok", "task_id": task_id, "reviewer_id": identity.user_id, "review_version": review.version})
        return response
    def decide(self, token: str, task_id: str, decision: Any) -> dict:
        identity = self._reviewer(token, "decide", task_id)
        review = self._own(identity, task_id, "decide")
        try:
            validate(schema("review_decision"), decision)
            check_decision(decision["action"], decision.get("value"))
            if decision["action"] == "accept_value" and not decision.get("rationale"):
                raise ValueError("accept_value needs a rationale")
        except (InvalidInput, ValueError, TypeError):
            raise self._deny("invalid_decision", "decide", task_id, identity.user_id) from None
        task = self.tasks.get(task_id)
        if task is None or task.state != "REVIEW_PENDING":
            raise self._deny("wrong_state", "decide", task_id, identity.user_id)
        now = self.clock()
        if epoch(now) > review.expires_at:
            raise self._deny("expired", "decide", task_id, identity.user_id)
        try:
            decided = self.reviews.decide(task_id, expected_version=decision["expected_version"], action=decision["action"],
                                          value=decision.get("value"), reviewer_id=identity.user_id, now=now)
        except StaleReview:
            raise self._deny("stale_review", "decide", task_id, identity.user_id) from None
        marked = decision["action"] == "accept_value" and review.candidate == UNKNOWN       # a value accepted with no document behind it
        record = self.packets.get_record("review", task_id) or {"decisions": []}
        record["decisions"].append({"review_version": decision["expected_version"], "reviewer_id": identity.user_id,
                                    "at": decided.decided_at, "action": decision["action"], "value": decision.get("value"),
                                    "rationale": decision.get("rationale"),
                                    **({NO_DOCUMENT_EVIDENCE: True} if marked else {})})
        self.packets.put_record("review", task_id, record)                 # protected: the rationale never goes to a log or an audit entry
        self.audit.record({"action": decision["action"], "outcome": "ok", "task_id": task_id, "reviewer_id": identity.user_id,
                           "review_version": decided.version, **({NO_DOCUMENT_EVIDENCE: True} if marked else {})})
        self.after_decision(task_id)
        return {"status": "recorded", "review_version": decided.version}
