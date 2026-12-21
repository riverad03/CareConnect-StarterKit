"""The review API: what a prior authorization reviewer can see and do, and how it is guarded.
Five calls: list the open reviews, view one review, decide one review, and find the review for a chat or for a workitem (the review panel
in the Genesys Cloud workspace opens with a conversation ID or a workitem ID, not a task ID). The same checks run on every call, in
this order, and any failure ends the call with a short fixed code and no content:
    1. who: the caller's access token is resolved by Genesys Cloud (roles.py). No token, a bad one, or a lookup that
       fails is "unauthenticated".
    2. role: the caller must hold the reviewer role. Otherwise "forbidden".
    3. the review: it must exist. A review belongs to the queue, not to a person: any holder of the reviewer role may list, view and decide
       it. A review that isn't there (or a handle that isn't a task ID) is "not_found".
    4. the decision's own rules (decide only): the schema, a rationale with accept_value, a value only with accept_value.
    5. state: the task must be waiting for review and the review must be pending and not past its time limit.
    6. version: the decision applies to the review version the reviewer was shown (the store enforces it atomically).
The by-conversation call adds one guard after the role: the caller must be an agent participant on that conversation, which Genesys Cloud
decides with the caller's own token (conversations.py). Not a participant, or anything unclear, is "forbidden". A conversation with no
linked task is "not_found". It returns the review while it is open, and once decided the determination and the fixed patient wording
the specialist may send (the same words the AVA would give), so the panel never writes patient text.
The by-workitem call is the same for a review whose patient is no longer in a chat (the panel also shows on workitems in the review queue).
After the role it adds one guard: the caller must be the workitem's ASSIGNEE, which Genesys Cloud decides with the caller's own token
(GET the workitem; it must be of this module's worktype and carry a task ID as its tag). Not the assignee, or anything unclear, is "forbidden".
One exception, so the panel can show the outcome: a workitem the decision has since closed no longer has an assignee, so the person who
RECORDED the decision on that task may still read it. Everyone else is refused as before.
A handle (a task ID) alone gets nothing: it never replaces steps 1 and 2. A model can't call this API.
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
from .conversations import ConversationLinks, Participation, Workitems, is_conversation_id
from .documents import PacketStore
from .reviews import ReviewStore, StaleReview, check_decision
UNKNOWN = "unknown"                                    # the candidate of a review that has no evidence (pipeline.UNKNOWN)
NO_DOCUMENT_EVIDENCE = "accepted_without_document_evidence"
NO_EVIDENCE_NOTICE = "no document evidence found"
from .responses import final_response, open_response
from .roles import AuthError, RoleLookup
from .schemas import schema
from .store import Task, TaskStore, epoch
from agent.rules import Decision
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
                 clock: Callable[[], datetime], audit: Optional[AuditSink] = None, after_decision: Optional[Callable[[str], Any]] = None,
                 links: Optional[ConversationLinks] = None, participation: Optional[Participation] = None,
                 reasons: Optional[dict] = None, messages: Optional[dict] = None, workitems: Optional[Workitems] = None):
        self.reviews, self.tasks, self.packets, self.roles = reviews, tasks, packets, roles
        self.reviewer_role, self.ai_label, self.clock = reviewer_role, ai_label, clock
        self.audit = audit or LogAudit()
        self.after_decision = after_decision or (lambda task_id: None)
        self.links, self.participation, self.reasons, self.messages = links, participation, reasons or {}, messages or {}
        self.workitems = workitems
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
    def _review(self, identity, task_id: Any, action: str):
        review = self.reviews.get(task_id) if isinstance(task_id, str) and _TASK_ID.match(task_id) else None
        if review is None:
            raise self._deny("not_found", action, task_id, identity.user_id)
        return review
    # ------------------------------------------------------------------ the calls
    def list_open(self, token: str) -> list[dict]:
        identity = self._reviewer(token, "list")
        found = []
        for review in self.reviews.list_open():
            task = self.tasks.get(review.task_id)
            if task is not None and task.state == "REVIEW_PENDING":
                found.append({"task_ref": task_ref(review.task_id), "task_id": review.task_id, "criterion_id": review.criterion_id,
                              "candidate": review.candidate, "review_version": review.version, "verifier_status": review.verifier_status,
                              "expires_at": review.expires_at})
        self.audit.record({"action": "list", "outcome": "ok", "reviewer_id": identity.user_id})
        return found
    def view(self, token: str, task_id: str) -> dict:
        identity = self._reviewer(token, "view", task_id)
        review = self._review(identity, task_id, "view")
        task = self.tasks.get(task_id)
        if task is None or task.state != "REVIEW_PENDING" or review.status != "pending":
            raise self._deny("wrong_state", "view", task_id, identity.user_id)
        response = self._review_view(task_id, review)
        if response is None:
            raise self._deny("wrong_state", "view", task_id, identity.user_id)
        self.audit.record({"action": "view", "outcome": "ok", "task_id": task_id, "reviewer_id": identity.user_id, "review_version": review.version})
        return response
    def _review_view(self, task_id: str, review) -> Optional[dict]:
        snapshot = self.packets.get_record("evidence", task_id)
        if snapshot is None:
            return None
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
        return response
    def _answer(self, task: Task) -> Optional[dict]:
        """The patient-facing result of a task that has one, built by the same code the AVA's answer uses. Fixed words, never model text."""
        try:
            if task.state == "DECIDED":
                stored = self.packets.get_record("result", task.task_id)
                if stored is None:
                    return None
                built = final_response(Decision(stored["determination"], stored["reason_code"]), self.reasons, False, task.task_id)
            elif task.state == "NEEDS_INFO":
                built = open_response("needs_info", task.task_id, self.messages)
            elif task.state in ("UNRESOLVED", "FAILED", "EXPIRED"):
                built = open_response("unresolved", task.task_id, self.messages)
            else:
                return None
        except (ValueError, KeyError, InvalidInput):
            return None                                                 # no fixed wording configured: show none rather than invent it
        return {k: built[k] for k in ("status", "determination", "reason_code", "message") if k in built}
    def _for_task(self, identity, task: Task, action: str) -> dict:
        """What the panel gets for a task, once the caller has been cleared for it: the open review, or the patient wording once there is a result."""
        response: dict = {"task_id": task.task_id, "task_ref": task_ref(task.task_id), "state": task.state, "ai_label": self.ai_label}
        review = self.reviews.get(task.task_id)
        if task.state == "REVIEW_PENDING" and review is not None and review.status == "pending":
            view = self._review_view(task.task_id, review)
            if view is not None:
                response["review"] = view
        answer = self._answer(task)
        if answer is not None:
            response["answer"] = answer
        validate(schema("review_conversation"), response)
        self.audit.record({"action": action, "outcome": "ok", "task_id": task.task_id, "reviewer_id": identity.user_id})
        return response
    def by_conversation(self, token: str, conversation_id: Any) -> dict:
        """The review for the chat the panel is open on. Role first, then 'an agent on this conversation' (Genesys Cloud decides)."""
        identity = self._reviewer(token, "by_conversation")
        if not is_conversation_id(conversation_id):
            raise self._deny("not_found", "by_conversation", None, identity.user_id)
        if self.participation is None or not self.participation.is_agent_on(token, conversation_id, identity.user_id):
            raise self._deny("forbidden", "by_conversation", None, identity.user_id)
        link = self.links.get(conversation_id) if self.links is not None else None
        task = self.tasks.get(link.task_id) if link is not None else None
        if task is None:
            raise self._deny("not_found", "by_conversation", None, identity.user_id)
        return self._for_task(identity, task, "by_conversation")
    def _decided_by(self, task_id: str) -> Optional[str]:
        decisions = (self.packets.get_record("review", task_id) or {}).get("decisions") or []
        return decisions[-1].get("reviewer_id") if decisions else None
    def by_workitem(self, token: str, workitem_id: Any) -> dict:
        """The review for the workitem the panel is open on. Role first, then 'the assignee of this workitem' (Genesys Cloud decides, with the
        caller's own token). Fail closed: no way to ask, a workitem that isn't ours, or no match is 'forbidden'."""
        identity = self._reviewer(token, "by_workitem")
        if not is_conversation_id(workitem_id):                       # a workitem ID has the same shape as a conversation ID
            raise self._deny("not_found", "by_workitem", None, identity.user_id)
        found = self.workitems.facts(token, workitem_id) if self.workitems is not None else None
        if found is None:
            raise self._deny("forbidden", "by_workitem", None, identity.user_id)
        assigned = found.assignee_id is not None and found.assignee_id == identity.user_id
        decided_here = found.closed and self._decided_by(found.task_id) == identity.user_id      # the closed workitem has no assignee left
        if not (assigned or decided_here):
            raise self._deny("forbidden", "by_workitem", found.task_id, identity.user_id)
        task = self.tasks.get(found.task_id)
        if task is None:
            raise self._deny("not_found", "by_workitem", found.task_id, identity.user_id)
        return self._for_task(identity, task, "by_workitem")
    def decide(self, token: str, task_id: str, decision: Any) -> dict:
        identity = self._reviewer(token, "decide", task_id)
        review = self._review(identity, task_id, "decide")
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
