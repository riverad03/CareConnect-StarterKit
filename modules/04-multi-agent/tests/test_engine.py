"""The workflow engine (spec 04-evidence-investigation, task 2.6; test T10).
Duplicate deliveries, crashes, a stalled worker, retries and dead letters, on both stores. Self-contained (E2).
"""
from __future__ import annotations
import json
import threading
from datetime import datetime, timedelta, timezone
import pytest
from investigation.engine import Engine, MemoryDeadLetters, Retryable, StepResult
from investigation.store import IllegalTransition
from test_store import store  # noqa: F401  (the memory and DynamoDB store fixture)
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
SUBJECT = "sk_" + "0123456789abcdef" * 2  # pragma: allowlist secret (a made-up subject key)
QUESTION = {"tenant": "demo", "subject_key": SUBJECT, "procedure_id": "scan", "plan_id": "plan_b", "criterion_id": "fact_one",
            "policy_version": "v1.abc"}
@pytest.fixture
def dead():
    return MemoryDeadLetters()
@pytest.fixture
def engine(store, dead):  # noqa: F811
    return Engine(store, dead, max_attempts=3, lease_seconds=60)
def admit(engine, kind="needs_investigation", now=NOW, **overrides):
    return engine.admit(**{**QUESTION, **overrides}, outcome_kind=kind, now=now, ttl_seconds=3600)
def reasons(store, task):
    return [(e["from_state"], e["to_state"], e["reason_code"]) for e in store.events(task.task_id)]
def to_state(state, reason="step"):
    return lambda task: StepResult(state, reason)
# ------------------------------------------------------------------ admission
def test_an_unknown_subject_fact_is_queued_for_investigation(engine, store):
    admission = admit(engine)
    assert admission.created and admission.task.state == "QUEUED"
    assert reasons(store, admission.task) == [("NEW", "RECEIVED", "created"), ("RECEIVED", "CHECKED", "facts_checked"),
                                              ("CHECKED", "QUEUED", "needs_investigation")]
def test_conflicting_facts_go_straight_to_review(engine, store):
    admission = admit(engine, "needs_reconciliation")
    assert admission.task.state == "REVIEW_PENDING"
    assert reasons(store, admission.task)[-1] == ("CHECKED", "REVIEW_PENDING", "conflicting_facts")
def test_a_duplicate_delivery_is_one_task_and_changes_nothing(engine, store):
    first = admit(engine)
    again = admit(engine)
    assert (first.created, again.created) == (True, False)
    assert again.task == first.task
    assert len(store.events(first.task.task_id)) == 3                    # no second set of events
def test_many_simultaneous_deliveries_make_one_task(engine, store):
    results = []
    def deliver():
        results.append(admit(engine))
    threads = [threading.Thread(target=deliver) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({r.task.task_id for r in results}) == 1 and sum(r.created for r in results) == 1
    task_id = results[0].task.task_id
    assert len(store.events(task_id)) == 3 and store.get(task_id).state == "QUEUED"
@pytest.mark.parametrize("stuck", ["RECEIVED", "CHECKED"])
def test_a_task_left_half_admitted_by_a_crash_is_finished_not_duplicated(engine, store, stuck):
    task, _ = store.create(**QUESTION, now=NOW, ttl_seconds=3600)                       # the crash happened after this
    if stuck == "CHECKED":
        task = store.update(task.task_id, expected_version=1, expected_state="RECEIVED", to_state="CHECKED", reason_code="facts_checked", now=NOW)
    admission = admit(engine)
    assert admission.task.task_id == task.task_id and admission.created is False
    assert admission.task.state == "QUEUED"
    assert [e["seq"] for e in store.events(task.task_id)] == [1, 2, 3]
def test_only_unresolved_outcomes_create_a_task(store, dead):  # noqa: F811
    class Spy:
        def __init__(self, inner):
            self.inner, self.creates = inner, 0
        def create(self, **kw):
            self.creates += 1
            return self.inner.create(**kw)
        def __getattr__(self, name):
            return getattr(self.inner, name)
    spy = Spy(store)
    engine = Engine(spy, dead)
    for kind in ("complete", "decided", "", "needs_something"):
        with pytest.raises(ValueError):
            admit(engine, kind)
    assert spy.creates == 0                              # the fast path writes no task
def test_a_new_rules_version_is_a_new_question(engine):
    first = admit(engine)
    second = admit(engine, policy_version="v2.def")
    assert second.created and second.task.task_id != first.task.task_id
# ------------------------------------------------------------------ a step
def test_a_step_moves_the_task_once_and_releases_its_lease(engine, store):
    task = admit(engine).task
    outcome = engine.run_step(task.task_id, "worker_a", to_state("INVESTIGATING", "started"), NOW)
    assert outcome.status == "done" and outcome.task.state == "INVESTIGATING"
    assert store.get(task.task_id).lease_owner is None
    assert reasons(store, task)[-1] == ("QUEUED", "INVESTIGATING", "started")
def test_a_step_can_record_the_execution(engine):
    task = admit(engine).task
    outcome = engine.run_step(task.task_id, "worker_a", lambda t: StepResult("INVESTIGATING", "started", {"execution_arn": "arn:example"}), NOW)
    assert outcome.task.execution_arn == "arn:example"
def test_a_busy_task_is_left_alone(engine, store):
    task = admit(engine).task
    store.acquire_lease(task.task_id, "worker_a", NOW, 60)
    called = []
    outcome = engine.run_step(task.task_id, "worker_b", lambda t: called.append(t) or StepResult("INVESTIGATING", "x"), NOW + timedelta(seconds=10))
    assert outcome.status == "busy" and called == []
    assert store.get(task.task_id).state == "QUEUED"
def test_a_crashed_workers_task_is_taken_over_after_its_lease_runs_out(engine, store):
    task = admit(engine).task
    store.acquire_lease(task.task_id, "worker_a", NOW, 60)           # worker_a took it, then died
    assert engine.run_step(task.task_id, "worker_b", to_state("INVESTIGATING"), NOW + timedelta(seconds=59)).status == "busy"
    done = engine.run_step(task.task_id, "worker_b", to_state("INVESTIGATING"), NOW + timedelta(seconds=61))
    assert done.status == "done" and done.task.state == "INVESTIGATING"
def test_a_stalled_worker_that_wakes_up_late_changes_nothing(engine, store):
    task = admit(engine).task
    later = NOW + timedelta(seconds=120)
    def slow_worker(t):
        # While worker_a is stuck inside its step, its lease runs out and worker_b finishes the same step.
        taken = engine.run_step(t.task_id, "worker_b", to_state("INVESTIGATING", "by_b"), later)
        assert taken.status == "done"
        return StepResult("INVESTIGATING", "by_a")
    outcome = engine.run_step(task.task_id, "worker_a", slow_worker, NOW)
    assert outcome.status == "superseded"
    assert reasons(store, task)[-1] == ("QUEUED", "INVESTIGATING", "by_b")
    assert len([e for e in store.events(task.task_id) if e["to_state"] == "INVESTIGATING"]) == 1     # one committed result
def test_an_illegal_move_is_a_bug_and_leaves_the_task_alone(engine, store):
    task = admit(engine).task
    with pytest.raises(IllegalTransition):
        engine.run_step(task.task_id, "worker_a", to_state("DECIDED"), NOW)         # QUEUED can't jump to DECIDED
    after = store.get(task.task_id)
    assert after.state == "QUEUED" and after.lease_owner is None                     # and the lease was released
# ------------------------------------------------------------------ retries and dead letters
def test_a_retryable_failure_is_retried_up_to_the_limit_then_fails_safely(engine, store, dead):
    task = admit(engine).task
    def timeout(t):
        raise Retryable("the model call timed out for the patient named Jane Doe")
    for attempt in (1, 2):
        outcome = engine.run_step(task.task_id, "worker_a", timeout, NOW, attempt=attempt)
        assert outcome.status == "retry" and store.get(task.task_id).state == "QUEUED" and dead.records == []
    last = engine.run_step(task.task_id, "worker_a", timeout, NOW, attempt=3)
    assert last.status == "dead" and last.task.state == "FAILED"
    assert reasons(store, task)[-1] == ("QUEUED", "FAILED", "retries_exhausted")
    assert dead.records == [{"task_id": task.task_id, "state": "QUEUED", "reason_code": "retries_exhausted", "attempts": 3,
                             "error_type": "Retryable", "at": "2026-10-27T14:00:00Z"}]
def test_a_failure_that_is_not_retryable_fails_at_once(engine, store, dead):
    task = admit(engine).task
    def broken(t):
        raise ValueError("secret clinical detail in an error message")
    outcome = engine.run_step(task.task_id, "worker_a", broken, NOW, attempt=1)
    assert outcome.status == "dead" and outcome.task.state == "FAILED"
    assert dead.records[0]["reason_code"] == "step_error" and dead.records[0]["error_type"] == "ValueError"
def test_nothing_from_an_error_message_is_kept_anywhere(engine, store, dead):
    task = admit(engine).task
    def broken(t):
        raise RuntimeError("Jane Doe, born 1970-05-06, has osteoarthritis")
    engine.run_step(task.task_id, "worker_a", broken, NOW)
    everything = json.dumps([dead.records, store.events(task.task_id), store.get(task.task_id).__dict__], default=str)
    for private in ("Jane", "1970", "osteoarthritis", "born"):
        assert private not in everything
def test_a_failed_task_is_not_an_answer_and_frees_the_question(engine, store):
    task = admit(engine).task
    engine.run_step(task.task_id, "worker_a", lambda t: (_ for _ in ()).throw(ValueError("x")), NOW)
    again = admit(engine)
    assert again.created and again.task.task_id != task.task_id
def test_a_failed_task_can_not_be_moved_again(engine):
    task = admit(engine).task
    engine.run_step(task.task_id, "worker_a", lambda t: (_ for _ in ()).throw(ValueError("x")), NOW)
    with pytest.raises(IllegalTransition):
        engine.run_step(task.task_id, "worker_a", to_state("INVESTIGATING"), NOW)
def test_engine_limits_must_be_sensible(store, dead):  # noqa: F811
    for kwargs in ({"max_attempts": 0}, {"lease_seconds": 0}):
        with pytest.raises(ValueError):
            Engine(store, dead, **kwargs)
# ------------------------------------------------------------------ the time limit
def test_a_waiting_task_past_its_limit_expires_without_an_answer(engine, store):
    for kind, expected in (("needs_investigation", "EXPIRED"), ("needs_reconciliation", "EXPIRED")):
        task = admit(engine, kind, criterion_id=f"c_{kind[6:10]}").task
        assert engine.expire(task.task_id, NOW + timedelta(seconds=3599)).state == task.state          # not yet
        expired = engine.expire(task.task_id, NOW + timedelta(seconds=3601))
        assert expired.state == expected
        assert reasons(store, task)[-1][2] == "time_limit"
def test_a_task_stuck_mid_step_past_its_limit_fails(engine):
    task = admit(engine).task
    engine.run_step(task.task_id, "worker_a", to_state("INVESTIGATING"), NOW)
    assert engine.expire(task.task_id, NOW + timedelta(seconds=3601)).state == "FAILED"
def test_an_answered_or_missing_task_is_left_alone(engine, store):
    assert engine.expire("tsk_" + "Z" * 32, NOW) is None
    task = admit(engine).task
    for state in ("INVESTIGATING", "VALIDATING", "VERIFYING", "REVIEW_PENDING", "RECHECKING", "DECIDED"):
        engine.run_step(task.task_id, "worker_a", to_state(state), NOW)
    assert engine.expire(task.task_id, NOW + timedelta(days=30)).state == "DECIDED"
def test_an_expired_task_frees_the_question(engine):
    task = admit(engine).task
    engine.expire(task.task_id, NOW + timedelta(seconds=3601))
    again = admit(engine, now=NOW + timedelta(seconds=3602))
    assert again.created and again.task.task_id != task.task_id
