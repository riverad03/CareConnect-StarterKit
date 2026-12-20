"""The steps between "a packet exists" and "there is an answer", and what each is allowed to do.
    start          QUEUED         -> INVESTIGATING
    investigate    INVESTIGATING  -> VALIDATING            the runtime stored a packet
    validate       VALIDATING     -> VERIFYING             provenance (provenance.py); nothing else passes
                   VALIDATING     -> REVIEW_PENDING        an unknown result (nothing found, or a stopped search): a person is asked, with no evidence
    verify         VERIFYING      -> REVIEW_PENDING        a second model reads the passages; a review is created
    apply_decision REVIEW_PENDING -> RECHECKING / NEEDS_INFO / UNRESOLVED     what the reviewer decided
    recheck        RECHECKING     -> DECIDED / REVIEW_PENDING / UNRESOLVED
In AWS each step is a state of the Step Functions state machine. This module is the same logic as plain functions, so it
runs and is tested without AWS. Every step is a handler for Engine.run_step: it runs only when the task is in the state it
handles, so a duplicate delivery does nothing, and every move is a conditional write.
The recheck is where a person's decision becomes usable. It runs the checks again with fresh data, because things change
while a review waits, and any failure stops the answer from being used:
    the rules version is the one the task started under; the plan is the same; the structured record doesn't now settle the
    question; the evidence still exists, with the same hashes, and is still applicable; the reviewer still holds the role; the
    review is the current one and its rationale is on file. Only then does the coordinator hand the accepted fact, as a
    reviewer-accepted fact, to the specialist (the existing A2A call), which runs the existing rules. Nothing else can.
"""
from __future__ import annotations
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional, Protocol, Sequence
from careconnect_lib.contracts import InvalidInput, validate
from .coordinator import Coordinator, Criterion, statuses_from_ehr
from .documents import DocumentStore, PacketStore
from .engine import Engine, Retryable, StepResult
from .provenance import Evidence, validate_packet
from .reviews import ReviewStore, StaleReview
from .roles import RoleLookup
from .schemas import schema
from .packet import STOP_GAPS
from .store import Task, TaskStore, epoch, iso
from .tools import ScopeContext
OWNER = "pipeline"
# The candidate of a review for an unknown result, and the marker on whatever a person accepts without a document behind it.
UNKNOWN = "unknown"
NO_DOCUMENT_EVIDENCE = "accepted_without_document_evidence"
# The tools that read documents. Their names and call counts are what a reviewer is told was searched (never a query or a result).
SEARCH_TOOLS = ("search_patient_documents", "read_document_passages", "get_document_metadata", "get_related_documents")
class SpecialistUnavailable(Exception):
    """The A2A call to the specialist failed in a way worth retrying (timeout, throttling)."""
class RuntimeRejected(RuntimeError):
    """The investigator runtime refused or couldn't run the task. Not retried."""
@dataclass(frozen=True)
class CurrentFacts:
    subject_key: str
    plan_id: str
    facts: list                       # module 08's get_coverage_facts_v2 facts: {id, status, source, as_of}
class FactsSource(Protocol):
    def current(self, subject_key: str) -> Optional[CurrentFacts]: ...
def searched_summary(trace: Sequence[dict]) -> list[dict]:
    """What the investigator did, by tool name and number of calls, from the trace. Never a query, a document or a result."""
    counts = {name: sum(1 for e in trace if e.get("tool") == name) for name in SEARCH_TOOLS}
    return [{"tool": name, "calls": n} for name, n in counts.items() if n]
def evidence_hash(evidence: Sequence[Evidence]) -> str:
    """A hash of what a reviewer was shown: which passages, where, and the hash of each source. If any of it changes it differs."""
    material = sorted([e.side, e.doc_id, e.version, e.passage, e.start, e.end, e.sha256] for e in evidence)
    return hashlib.sha256(json.dumps(material).encode()).hexdigest()
class Pipeline:
    def __init__(self, *, engine: Engine, store: TaskStore, documents: DocumentStore, packets: PacketStore, reviews: ReviewStore,
                 roles: RoleLookup, coordinator: Coordinator, verifier: Any, facts: FactsSource, specialist: Callable[[dict], dict],
                 invoke_runtime: Callable[[str], dict], clock: Callable[[], datetime], policy_version: str, reviewer_role: str,
                 review_ttl_seconds: int, assigner: Callable[[Task], Optional[str]] = lambda task: None):
        self.engine, self.store, self.documents, self.packets, self.reviews, self.roles = engine, store, documents, packets, reviews, roles
        self.coordinator, self.verifier, self.facts, self.specialist, self.invoke_runtime = coordinator, verifier, facts, specialist, invoke_runtime
        self.clock, self.policy_version, self.reviewer_role, self.review_ttl, self.assigner = clock, policy_version, reviewer_role, review_ttl_seconds, assigner
    # ------------------------------------------------------------------ helpers
    def _criterion(self, task: Task) -> Criterion:
        for c in self.coordinator.criteria:
            if (c.id, c.procedure_id, c.plan_id) == (task.criterion_id, task.procedure_id, task.plan_id):
                return c
        raise RuntimeError("the scenario no longer lists this criterion")
    def _scope(self, task: Task, criterion: Criterion) -> ScopeContext:
        return ScopeContext(task.tenant, task.subject_key, task.task_id, task.procedure_id, task.criterion_id, task.policy_version, criterion.source_types)
    def _validate(self, task: Task, packet: dict):
        criterion = self._criterion(task)
        return validate_packet(packet, self._scope(task, criterion), self.documents, now=self.clock(), freshness_days=criterion.freshness_days)
    def _new_review(self, task: Task, candidate: str, evidence_hash_value: str, verifier_status: str):
        return self.reviews.create(task_id=task.task_id, assigned_to=self.assigner(task), criterion_id=task.criterion_id, policy_version=task.policy_version,
                                   candidate=candidate, evidence_hash=evidence_hash_value, verifier_status=verifier_status, now=self.clock(),
                                   ttl_seconds=self.review_ttl)
    def _note(self, task_id: str, entry: dict) -> None:
        """Add one observable action (a check and its outcome, by code) to the task's trace. Never text."""
        self.packets.put_trace(task_id, (self.packets.get_trace(task_id) or []) + [entry])
    def _run(self, task_id: str, handler: Callable[[Task], Optional[StepResult]]):
        return self.engine.run_step(task_id, OWNER, handler, self.clock())
    # ------------------------------------------------------------------ the steps
    def start(self, task: Task) -> Optional[StepResult]:
        return StepResult("INVESTIGATING", "started") if task.state == "QUEUED" else None
    def investigate(self, task: Task) -> Optional[StepResult]:
        if task.state != "INVESTIGATING":
            return None
        response = self.invoke_runtime(task.task_id)
        if response.get("status") == "noop":
            return None
        if response.get("status") != "ok":
            raise RuntimeRejected("the runtime did not run the investigation")
        return StepResult("VALIDATING", "packet_stored")
    def validate(self, task: Task) -> Optional[StepResult]:
        if task.state != "VALIDATING":
            return None
        packet = self.packets.get(task.task_id)
        if packet is None:
            return StepResult("UNRESOLVED", "no_packet")
        validation = self._validate(task, packet)
        self._note(task.task_id, {"tool": "provenance", "outcome": validation.kind, "citations": validation.codes()})
        if validation.kind == "quarantined":
            self.packets.quarantine(task.task_id)                       # sealed: the review side can't read it
            return StepResult("UNRESOLVED", "quarantined")
        if validation.kind == "invalid":
            return StepResult("UNRESOLVED", "invalid_evidence")
        if validation.kind == "no_evidence":
            return self._unknown_result(task, packet)
        self.packets.put_record("evidence", task.task_id, {
            "evidence": [{"id": f"e{i}", "side": e.side, "document": e.doc_id, "version": e.version, "passage": e.passage, "start": e.start,
                          "end": e.end, "source_type": e.source_type, "date": e.date, "passage_text": e.passage_text, "quote": e.quote,
                          "interpretation": e.interpretation} for i, e in enumerate(validation.evidence, start=1)],
            "gaps": packet["gaps"], "verifier": {"status": "unavailable", "reason": "not_run", "findings": []}})
        return StepResult("VERIFYING", "citations_valid")
    def _unknown_result(self, task: Task, packet: dict) -> StepResult:
        """Nothing was found (the model said so, or the search stopped at a limit). That is not an answer and not a "no": ask a person.
        The review has no evidence. It carries the gaps (a stopped search's gaps are fixed words) and what was searched, by name and count."""
        reason = packet.get("stop_reason")
        gaps = [STOP_GAPS[reason]] if reason in STOP_GAPS and reason != "no_results" else list(packet["gaps"])
        self.packets.put_record("evidence", task.task_id, {
            "evidence": [], "gaps": gaps, "searched": searched_summary(self.packets.get_trace(task.task_id) or []),
            "verifier": {"status": "unavailable", "reason": "nothing_to_verify", "findings": []}})
        self._new_review(task, UNKNOWN, evidence_hash(()), "unavailable")
        return StepResult("REVIEW_PENDING", "unknown_result")
    def verify(self, task: Task) -> Optional[StepResult]:
        if task.state != "VERIFYING":
            return None
        packet, snapshot = self.packets.get(task.task_id), self.packets.get_record("evidence", task.task_id)
        if packet is None or snapshot is None:
            return StepResult("UNRESOLVED", "no_snapshot")
        validation = self._validate(task, packet)                        # again: the documents could have changed since the last step
        if not validation.usable:
            return StepResult("UNRESOLVED", "evidence_changed")
        criterion = self._criterion(task)
        result = self.verifier.verify(definition=criterion.definition, assessment=packet["assessment"], evidence=list(validation.evidence),
                                      criterion_id=task.criterion_id, task_id=task.task_id)
        self._note(task.task_id, {"tool": "verifier", "outcome": result.status, **({"reason": result.reason} if result.reason else {})})
        snapshot["verifier"] = {"status": result.status, **({"reason": result.reason} if result.reason else {}),
                                "findings": [{"evidence": f.evidence, "status": f.status, "flags": list(f.flags)} for f in result.findings]}
        self.packets.put_record("evidence", task.task_id, snapshot)
        self._new_review(task, packet["assessment"], evidence_hash(validation.evidence), result.status)
        return StepResult("REVIEW_PENDING", "review_created")
    def ensure_review(self, task: Task) -> None:
        """Conflicting structured facts reach REVIEW_PENDING with no documents: give the person something to decide on."""
        if task.state != "REVIEW_PENDING" or self.reviews.get(task.task_id) is not None:
            return
        self.packets.put_record("evidence", task.task_id, {"evidence": [], "gaps": ["The structured records disagree about this criterion."],
                                                           "verifier": {"status": "unavailable", "reason": "nothing_to_verify", "findings": []}})
        self._new_review(task, "facts_conflict", evidence_hash([]), "unavailable")
    # ------------------------------------------------------------------ what the person decided
    def apply_decision(self, task: Task) -> Optional[StepResult]:
        if task.state != "REVIEW_PENDING":
            return None
        review = self.reviews.get(task.task_id)
        if review is None or review.status != "decided":
            return None
        if review.decision_action == "accept_value":
            return StepResult("RECHECKING", "review_accepted")
        # Rejecting, deferring or asking for more information never carries a value, and never becomes a "no".
        return StepResult(*{"reject_candidate": ("UNRESOLVED", "candidate_rejected"), "request_information": ("NEEDS_INFO", "information_requested"),
                            "defer": ("UNRESOLVED", "deferred")}[review.decision_action])
    # ------------------------------------------------------------------ the recheck
    def _problem(self, task: Task, review) -> Optional[tuple[str, str]]:
        """('invalidated' | 'unresolved', code) for the first check that fails, or None when everything still holds."""
        now = self.clock()
        if review.decision_action != "accept_value" or review.decision_value not in ("true", "false") or not review.decided_by:
            return ("invalidated", "stale_review")
        record = self.packets.get_record("review", task.task_id) or {"decisions": []}
        mine = [d for d in record["decisions"] if d["review_version"] == review.version - 1 and d["action"] == "accept_value"]
        if not mine or not mine[-1].get("rationale") or mine[-1]["reviewer_id"] != review.decided_by:
            return ("invalidated", "rationale_missing")
        if task.policy_version != self.policy_version or review.policy_version != task.policy_version:
            return ("unresolved", "policy_changed")
        current = self.facts.current(task.subject_key)
        if current is None:
            return ("unresolved", "facts_unavailable")
        if current.subject_key != task.subject_key:
            return ("unresolved", "subject_mismatch")
        if current.plan_id != task.plan_id:
            return ("unresolved", "plan_changed")
        try:
            outcome = self.coordinator.evaluate(task.procedure_id, current.plan_id, statuses_from_ehr(current.facts), now)
        except (ValueError, KeyError, TypeError):
            return ("unresolved", "facts_invalid")
        if outcome.kind == "complete":
            return ("unresolved", "facts_changed")                       # the structured record now settles it: a person's reading isn't needed
        if review.candidate != "facts_conflict":
            packet = self.packets.get(task.task_id)
            if packet is None:
                return ("unresolved", "evidence_changed")
            validation = self._validate(task, packet)
            # An unknown result has no evidence: the check passes on the empty set (and fails if the packet somehow cites something now).
            if review.candidate == UNKNOWN:
                if validation.kind != "no_evidence" or evidence_hash(validation.evidence) != review.evidence_hash:
                    return ("unresolved", "evidence_changed")
            elif not validation.usable or evidence_hash(validation.evidence) != review.evidence_hash:
                return ("unresolved", "evidence_changed")
        roles = self.roles.roles_of(review.decided_by)
        if roles is None or self.reviewer_role not in roles:
            return ("invalidated", "reviewer_not_authorized")
        return None
    def recheck(self, task: Task) -> Optional[StepResult]:
        if task.state != "RECHECKING":
            return None
        review = self.reviews.get(task.task_id)
        if review is None:
            return StepResult("UNRESOLVED", "review_missing")
        if review.status == "pending":                                    # a crash after the new review was made: finish the move
            return StepResult("REVIEW_PENDING", "review_invalidated")
        now = self.clock()
        if review.status == "invalidated":
            self._new_review(task, review.candidate, review.evidence_hash, review.verifier_status)
            return StepResult("REVIEW_PENDING", "review_invalidated")
        problem = self._problem(task, review)
        if problem is not None:
            kind, code = problem
            try:
                self.reviews.invalidate(task.task_id, expected_version=review.version, reason_code=code, now=now)
            except StaleReview:
                return StepResult("REVIEW_PENDING", "review_invalidated") if kind == "invalidated" else StepResult("UNRESOLVED", code)
            if kind == "invalidated":
                self._new_review(task, review.candidate, review.evidence_hash, review.verifier_status)
                return StepResult("REVIEW_PENDING", "review_invalidated")
            return StepResult("UNRESOLVED", code)
        return self._resume_to_policy(task, review)
    def _resume_to_policy(self, task: Task, review) -> StepResult:
        """The accepted fact goes to the specialist as the unchanged version 1 request, through the coordinator."""
        status = {"criterion_id": task.criterion_id, "status": review.decision_value, "source": "reviewer_accepted", "as_of": review.decided_at[:10]}
        validate(schema("fact_status"), status)
        outcome = self.coordinator.evaluate(task.procedure_id, task.plan_id, [status], self.clock())
        if outcome.kind != "complete":
            return StepResult("UNRESOLVED", "not_complete")
        request = {"procedure_id": task.procedure_id, "plan_id": task.plan_id, "facts": list(outcome.facts)}
        validate(schema("pa_request"), request)
        try:
            reply = self.specialist(request)
        except SpecialistUnavailable as exc:
            raise Retryable("the specialist could not be reached") from exc
        try:
            validate(schema("pa_result"), reply)
        except InvalidInput:
            return StepResult("UNRESOLVED", "specialist_refused")
        evidence = (self.packets.get_record("evidence", task.task_id) or {"evidence": []})["evidence"]
        self.packets.put_record("result", task.task_id, {
            "determination": reply["determination"], "reason_code": reply["reason_code"], "accepted_value": review.decision_value,
            "accepted_by": review.decided_by, "review_version": review.version, "policy_version": task.policy_version, "decided_at": iso(self.clock()),
            "evidence": [f"{e['document']}:{e['version']}:{e['passage']}" for e in evidence],
            **({NO_DOCUMENT_EVIDENCE: True} if review.candidate == UNKNOWN else {})})
        return StepResult("DECIDED", "recheck_passed")
    # ------------------------------------------------------------------ drivers (in AWS, the state machine does this)
    def advance(self, task_id: str) -> Task:
        """Run the automatic steps until the task waits for a person or ends."""
        for handler in (self.start, self.investigate, self.validate, self.verify):
            if self._run(task_id, handler).status not in ("done", "noop"):
                break
        task = self.store.get(task_id)
        self.ensure_review(task)
        return self.store.get(task_id)
    def resume(self, task_id: str) -> Task:
        """After a decision: act on it, and recheck if it was an acceptance."""
        for handler in (self.apply_decision, self.recheck):
            self._run(task_id, handler)
        return self.store.get(task_id)
    def result_for(self, task_id: str) -> Optional[dict]:
        return self.packets.get_record("result", task_id)
