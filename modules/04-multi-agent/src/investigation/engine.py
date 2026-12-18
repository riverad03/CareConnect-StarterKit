"""The workflow engine: admit a task once, run its steps one at a time, fail safely.
It sits on the task store and holds the rules that make duplicates and crashes harmless:
- Admission is idempotent. The same question (same subject, procedure, criterion and rules
  version) is one task however many times it arrives, and a task left half-admitted by a
  crash is finished by the next request, not duplicated.
- A step runs only while its worker holds the task's lease. A worker that stalls loses the
  lease when it runs out; another worker takes over. If the stalled one wakes up later, its
  write loses to the version check and changes nothing ("superseded").
- A step that fails in a way worth retrying is retried a limited number of times. When the
  limit is reached, or the failure isn't retryable, the task moves to FAILED, and a
  dead-letter record (IDs, a state, a reason code, the error's class name) is sent. Nothing
  here ever sends a message, a query or text.
- Every move goes through the store, so the transition table (states.py) and the
  one-event-per-move rule apply to everything the engine does.
Facts that are already complete never reach this module: that path (the fast path) writes no
task, because it has nothing to investigate and no one to review.
In AWS the same rules map onto Step Functions (the retry and timeout settings), the lease
(the worker-recovery case) and an SQS dead-letter queue.
"""
from __future__ import annotations
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional, Protocol
from careconnect_lib.contracts import validate
from . import observability
from .schemas import schema
from .store import StaleVersion, Task, TaskStore, iso
ADMIT_KINDS = {"needs_investigation": ("QUEUED", "needs_investigation"), "needs_reconciliation": ("REVIEW_PENDING", "conflicting_facts")}
class Retryable(Exception):
    """A step failed in a way that may work next time (a timeout, throttling). Anything else is not retried."""
@dataclass(frozen=True)
class Admission:
    task: Task
    created: bool
@dataclass(frozen=True)
class StepResult:
    to_state: str
    reason_code: str
    fields: Optional[dict] = None
@dataclass(frozen=True)
class StepOutcome:
    status: str                   # done | noop | busy | superseded | retry | dead
    task: Optional[Task] = None
class DeadLetterSink(Protocol):
    def send(self, record: dict) -> None: ...
class MemoryDeadLetters:
    def __init__(self) -> None:
        self.records: list[dict] = []
    def send(self, record: dict) -> None:
        validate(schema("dead_letter"), record)
        self.records.append(dict(record))
class SqsDeadLetters:
    """The dead-letter queue. The record is the dead_letter schema: IDs, a state, a reason code, a count and an error class name."""
    def __init__(self, queue_url: str, client=None):
        if not queue_url:
            raise ValueError("no dead-letter queue URL")
        self.queue_url = queue_url
        self.client = client
    def send(self, record: dict) -> None:
        validate(schema("dead_letter"), record)
        if self.client is None:
            import boto3
            self.client = boto3.client("sqs")
        self.client.send_message(QueueUrl=self.queue_url, MessageBody=json.dumps(record, sort_keys=True))
class NullDeadLetters:
    """For code that only admits tasks (the bridge) and never runs a step, so there is nothing to dead-letter."""
    def send(self, record: dict) -> None:
        raise RuntimeError("this process doesn't run steps")
class Engine:
    def __init__(self, store: TaskStore, dead_letters: DeadLetterSink, *, max_attempts: int = 3, lease_seconds: int = 60):
        if max_attempts < 1 or lease_seconds < 1:
            raise ValueError("max_attempts and lease_seconds must be 1 or more")
        self.store, self.dead_letters, self.max_attempts, self.lease_seconds = store, dead_letters, max_attempts, lease_seconds
    # ------------------------------------------------------------------ admission
    def admit(self, *, tenant: str, subject_key: str, procedure_id: str, plan_id: str, criterion_id: str, policy_version: str,
              outcome_kind: str, now: datetime, ttl_seconds: int) -> Admission:
        """One task for this question. Safe to call again with the same question, before or after a crash."""
        if outcome_kind not in ADMIT_KINDS:
            raise ValueError("only needs_investigation and needs_reconciliation are admitted")
        target, reason = ADMIT_KINDS[outcome_kind]
        task, created = self.store.create(tenant=tenant, subject_key=subject_key, procedure_id=procedure_id, plan_id=plan_id,
                                          criterion_id=criterion_id, policy_version=policy_version, now=now, ttl_seconds=ttl_seconds)
        # Finish what a crash may have left half done. Each move is conditional, so two requests can't both make it.
        for _ in range(4):
            if task.state == "RECEIVED":
                task = self._move(task, "CHECKED", "facts_checked", now)
            elif task.state == "CHECKED":
                task = self._move(task, target, reason, now)
            else:
                break
        return Admission(task, created)
    def _move(self, task: Task, to_state: str, reason: str, now: datetime, fields: Optional[dict] = None) -> Task:
        try:
            moved = self.store.update(task.task_id, expected_version=task.version, expected_state=task.state, to_state=to_state,
                                      reason_code=reason, now=now, fields=fields)
        except StaleVersion:
            return self.store.get(task.task_id) or task      # someone else moved it: carry on from where it is now
        observability.moved(task.state, moved, reason)
        return moved
    # ------------------------------------------------------------------ a step
    def run_step(self, task_id: str, owner: str, handler: Callable[[Task], Optional[StepResult]], now: datetime, attempt: int = 1) -> StepOutcome:
        """Run one step under the task's lease. `attempt` is 1 for the first try (Step Functions supplies it).
        A handler returns None when the task isn't in the state it handles, for example a duplicate delivery of a step
        that already ran. Nothing is written and the outcome is "noop"."""
        if not self.store.acquire_lease(task_id, owner, now, self.lease_seconds):
            return StepOutcome("busy", self.store.get(task_id))
        try:
            task = self.store.get(task_id)
            try:
                result = handler(task)
            except Retryable as exc:
                if attempt < self.max_attempts:
                    return StepOutcome("retry", task)
                return self._fail(task, now, "retries_exhausted", attempt, exc)
            except Exception as exc:     # noqa: BLE001 - recorded by class name only
                return self._fail(task, now, "step_error", attempt, exc)
            if result is None:
                return StepOutcome("noop", task)
            try:
                moved = self.store.update(task.task_id, expected_version=task.version, expected_state=task.state, to_state=result.to_state,
                                          reason_code=result.reason_code, now=now, fields=result.fields)
            except StaleVersion:
                return StepOutcome("superseded", self.store.get(task_id))     # a later owner already moved it: this result is dropped
            observability.moved(task.state, moved, result.reason_code)
            return StepOutcome("done", moved)
        finally:
            self.store.release_lease(task_id, owner)
    def _fail(self, task: Task, now: datetime, reason: str, attempts: int, exc: Exception) -> StepOutcome:
        try:
            failed = self.store.update(task.task_id, expected_version=task.version, expected_state=task.state, to_state="FAILED",
                                       reason_code=reason, now=now)
        except StaleVersion:
            return StepOutcome("superseded", self.store.get(task.task_id))
        observability.moved(task.state, failed, reason)
        self.dead_letters.send({"task_id": task.task_id, "state": task.state, "reason_code": reason, "attempts": attempts,
                                "error_type": _class_name(exc), "at": iso(now)})
        return StepOutcome("dead", failed)
    # ------------------------------------------------------------------ time limit
    def expire_review(self, task_id: str, now: datetime) -> Optional[Task]:
        """The wait for a person ran out (the state machine's timeout). Not an answer: nothing is decided, and a person can ask again."""
        task = self.store.get(task_id)
        if task is not None and task.state == "REVIEW_PENDING":
            return self._move(task, "EXPIRED", "review_ttl", now)
        return task
    def expire(self, task_id: str, now: datetime) -> Optional[Task]:
        """A task past its time limit becomes EXPIRED (waiting) or FAILED (mid-step). Not an answer either way."""
        task = self.store.get(task_id)
        if task is None or task.expires_at >= int(now.timestamp()):
            return task
        if task.state in ("QUEUED", "REVIEW_PENDING"):
            return self._move(task, "EXPIRED", "time_limit", now)
        if task.state in ("RECEIVED", "CHECKED", "INVESTIGATING", "VALIDATING", "VERIFYING", "RECHECKING"):
            return self._move(task, "FAILED", "time_limit", now)
        return task
def _class_name(exc: Exception) -> str:
    name = type(exc).__name__
    return name if re.match(r"^[A-Za-z][A-Za-z0-9_]{0,63}$", name) else "Exception"
