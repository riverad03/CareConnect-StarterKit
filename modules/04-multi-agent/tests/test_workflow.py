"""The Step Functions tasks (spec 04-evidence-investigation, task 5.1): what each one does, and what none of them may do.
The state machine only sequences these calls; here they run over the same stack as the pipeline tests, with a recording
stand-in for SendTaskSuccess. Waking a paused execution happens once, and an expired or invalid task is never answered.
"""
from __future__ import annotations
import json
import pytest
from moto import mock_aws
import boto3
from fakes import FakeBedrock, FakeAuditLog, governed
from careconnect_lib.contracts import InvalidInput
from investigation.engine import SqsDeadLetters
from investigation.facts_source import Module08Facts, lambda_invoke
from investigation.pipeline import CurrentFacts
from investigation.review_api import ReviewDenied
from investigation.waits import DynamoWaitStore, MemoryWaitStore
from investigation.workflow import Workflow
from stack import A, B, NURSE, NURSE_TOKEN, Stack, ehr_fact, script_confirmed
TOKEN = "AAAAAAAA-wait-token-for-one-pause"  # careconnect:allow-hardcoded: a made-up wait-token label for tests  # pragma: allowlist secret
class Wake:
    """A recording SendTaskSuccess."""
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail
    def __call__(self, token, output):
        if self.fail:
            raise RuntimeError("TaskTimedOut")
        self.calls.append((token, output))
def build(wake=None, **kw):
    s = Stack(**kw)
    s.wake = wake or Wake()
    s.waits = MemoryWaitStore()
    s.workflow = Workflow(pipeline=s.pipeline, tasks=s.tasks, reviews=s.reviews, waits=s.waits, engine=s.engine, send_success=s.wake,
                          clock=lambda: s.now, wait_ttl_seconds=72 * 3600)
    s.api.after_decision = s.workflow.release_wait               # in the deployment the review API wakes the execution; the next task does the rest
    return s
def start(s, script=script_confirmed):
    """A task admitted but not yet advanced, as the state machine finds it."""
    result = s.ask(script, advance=False)
    s.runtime_deps.model = governed(FakeBedrock(script(result.task.task_id)), FakeAuditLog())
    return result.task.task_id
# ------------------------------------------------------------------ the happy path, in the order the state machine runs it
def test_advance_register_wake_resume_decided():
    s = build()
    task_id = start(s)
    assert s.workflow.advance({"task_id": task_id}) == {"task_id": task_id, "state": "REVIEW_PENDING"}
    s.workflow.register_wait({"task_id": task_id, "token": TOKEN})
    assert s.wake.calls == []                                                  # a person hasn't decided: the execution stays paused
    s.accept(task_id)
    assert s.wake.calls == [(TOKEN, {"task_id": task_id})]                     # woken once, with an ID and nothing else
    assert s.counters["specialist_calls"] == 0                                 # waking decides nothing
    assert s.workflow.resume({"task_id": task_id}) == {"task_id": task_id, "state": "DECIDED"}
    assert s.counters["specialist_calls"] == 1 and s.pipeline.result_for(task_id)["determination"] == "not_required"
def test_a_decision_made_before_the_pause_begins_releases_it_at_once():
    s = build()
    task_id = start(s)
    s.workflow.advance({"task_id": task_id})
    s.accept(task_id)                                                          # nobody is paused yet: nothing to wake
    assert s.wake.calls == []
    s.workflow.register_wait({"task_id": task_id, "token": TOKEN})
    assert s.wake.calls == [(TOKEN, {"task_id": task_id})]
def test_a_pause_for_a_task_that_already_moved_on_is_released():
    s = build()
    task_id = start(s)
    s.workflow.advance({"task_id": task_id})
    s.accept(task_id)
    s.workflow.resume({"task_id": task_id})
    s.workflow.register_wait({"task_id": task_id, "token": TOKEN})
    assert len(s.wake.calls) == 1
def test_one_wait_is_woken_once_however_many_times_it_is_asked():
    s = build()
    task_id = start(s)
    s.workflow.advance({"task_id": task_id})
    s.workflow.register_wait({"task_id": task_id, "token": TOKEN})
    s.accept(task_id)
    assert [s.workflow.release_wait(task_id) for _ in range(3)] == [False, False, False]
    assert len(s.wake.calls) == 1
def test_a_wake_that_fails_is_not_an_error_for_the_person_who_decided():
    s = build(Wake(fail=True))
    task_id = start(s)
    s.workflow.advance({"task_id": task_id})
    s.workflow.register_wait({"task_id": task_id, "token": TOKEN})
    assert s.accept(task_id)["status"] == "recorded"                           # the decision is recorded even if the execution can't be woken
    assert s.workflow.resume({"task_id": task_id})["state"] == "DECIDED"      # and the next task still finishes it
def test_repeating_advance_changes_nothing():
    s = build()
    task_id = start(s)
    first = s.workflow.advance({"task_id": task_id})
    events = len(s.tasks.events(task_id))
    assert s.workflow.advance({"task_id": task_id}) == first and len(s.tasks.events(task_id)) == events
def test_a_recheck_that_makes_a_new_review_goes_back_to_waiting():
    s = build()
    task_id = start(s)
    s.workflow.advance({"task_id": task_id})
    s.workflow.register_wait({"task_id": task_id, "token": TOKEN})
    s.roles.current[NURSE] = frozenset()                                        # the reviewer loses the role before the recheck
    s.api.after_decision = s.workflow.release_wait
    s.roles.current[NURSE] = frozenset({"CareConnect PA Reviewer (demo)"})
    s.accept(task_id)
    s.roles.current[NURSE] = frozenset()
    assert s.workflow.resume({"task_id": task_id})["state"] == "REVIEW_PENDING"   # the state machine's Choice sends it back to the wait
    s.workflow.register_wait({"task_id": task_id, "token": "second-pause-token"})  # careconnect:allow-hardcoded: made-up  # pragma: allowlist secret
    assert len(s.wake.calls) == 1                                               # the second pause stays paused until a new decision
    assert s.counters["specialist_calls"] == 0
# ------------------------------------------------------------------ the wait ran out
def test_expiry_is_not_an_answer_and_closes_the_review():
    s = build()
    task_id = start(s)
    s.workflow.advance({"task_id": task_id})
    s.workflow.register_wait({"task_id": task_id, "token": TOKEN})
    assert s.workflow.expire({"task_id": task_id}) == {"task_id": task_id, "state": "EXPIRED"}
    assert s.reviews.get(task_id).status == "invalidated" and s.reviews.get(task_id).invalid_reason == "expired"
    assert s.pipeline.result_for(task_id) is None and s.counters["specialist_calls"] == 0
    assert s.waits.take(task_id) is None                                        # the token is gone
    with pytest.raises(ReviewDenied):
        s.accept(task_id)                                                       # a late decision is refused
    assert s.pipeline.result_for(task_id) is None
def test_expiry_of_a_task_that_was_already_decided_changes_nothing():
    s = build()
    task_id = start(s)
    s.workflow.advance({"task_id": task_id})
    s.accept(task_id)
    s.workflow.resume({"task_id": task_id})
    assert s.workflow.expire({"task_id": task_id})["state"] == "DECIDED"
    assert s.reviews.get(task_id).status == "decided"
# ------------------------------------------------------------------ what an event may carry
@pytest.mark.parametrize("event", [None, {}, {"task_id": 5}, {"task_id": "not-a-task"}, {"task_id": "tsk_" + "a" * 31}, "tsk_" + "a" * 32])
@pytest.mark.parametrize("step", ["advance", "resume", "expire"])
def test_a_bad_event_is_refused_before_anything_is_touched(step, event):
    s = build()
    with pytest.raises(ValueError):
        getattr(s.workflow, step)(event)
    assert s.counters["specialist_calls"] == 0
def test_a_pause_needs_a_token():
    s = build()
    task_id = start(s)
    for event in ({"task_id": task_id}, {"task_id": task_id, "token": ""}, {"task_id": task_id, "token": 5}):
        with pytest.raises(ValueError):
            s.workflow.register_wait(event)
def test_outputs_carry_an_id_and_a_state_only():
    s = build()
    task_id = start(s)
    out = s.workflow.advance({"task_id": task_id})
    assert set(out) == {"task_id", "state"}
    s.workflow.register_wait({"task_id": task_id, "token": TOKEN})
    s.accept(task_id)
    for result in (out, s.workflow.resume({"task_id": task_id}), s.wake.calls[0][1]):
        text = json.dumps(result)
        for private in ("Imaging", "osteoarthritis", "rationale", TOKEN):
            assert private not in text
# ------------------------------------------------------------------ the token store
@pytest.fixture(params=["memory", "dynamodb"])
def waits(request, monkeypatch):
    if request.param == "memory":
        yield MemoryWaitStore()
        return
    for k, v in (("AWS_ACCESS_KEY_ID", "testing"), ("AWS_SECRET_ACCESS_KEY", "testing"), ("AWS_DEFAULT_REGION", "us-east-1")):  # pragma: allowlist secret
        monkeypatch.setenv(k, v)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="t", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}])
        yield DynamoWaitStore("t")
TASK = "tsk_" + "a" * 32
def test_a_token_is_handed_out_once(waits):
    waits.put(TASK, TOKEN, 100)
    assert waits.take(TASK) == TOKEN
    assert waits.take(TASK) is None
def test_nothing_waiting_gives_nothing(waits):
    assert waits.take(TASK) is None
def test_a_second_pause_replaces_the_first(waits):
    waits.put(TASK, "first", 100)
    waits.put(TASK, "second", 100)
    assert waits.take(TASK) == "second"
@pytest.mark.parametrize("task_id", ["", "x", "tsk_short", None])
def test_the_store_refuses_anything_that_is_not_a_task_id(waits, task_id):
    with pytest.raises(ValueError):
        waits.put(task_id, TOKEN, 1)
    with pytest.raises(ValueError):
        waits.take(task_id)
# ------------------------------------------------------------------ module 08 facts, as the recheck reads them
SUBJECT = "sk_" + "0" * 32
def reply(**changes):
    base = {"status": "ok", "plan_id": "plan_b", "subject_key": SUBJECT, "facts": [ehr_fact("unknown")]}
    return {**base, **changes}
def test_a_good_reply_becomes_current_facts_and_asks_by_subject_key_only():
    sent = []
    facts = Module08Facts(lambda payload: sent.append(payload) or reply())
    got = facts.current(SUBJECT)
    assert got == CurrentFacts(SUBJECT, "plan_b", [ehr_fact("unknown")])
    assert sent == [{"operation": "get_coverage_facts_for_subject", "input": {"subject_key": SUBJECT}}]
@pytest.mark.parametrize("bad", [
    {"status": "not_found", "reason_code": "subject_not_found"}, reply(subject_key="sk_" + "1" * 32), reply(patient_id="p-001"),
    reply(facts=[{"id": "fact_one", "status": "yes", "source": "structured", "as_of": None}]), {}, [], "ok", None])
def test_anything_unexpected_is_cant_read_it(bad):
    assert Module08Facts(lambda payload: bad).current(SUBJECT) is None
def test_a_failed_call_is_cant_read_it_and_logs_no_message(capsys):
    def boom(payload):
        raise RuntimeError("patient Alex Example, born 1980")
    assert Module08Facts(boom).current(SUBJECT) is None
    assert "Alex" not in capsys.readouterr().out
def test_the_lambda_invoke_adapter_raises_on_a_function_error_and_decodes_a_reply():
    class Body:
        def __init__(self, data): self.data = data
        def read(self): return self.data
    class Client:
        def __init__(self, response): self.response, self.sent = response, []
        def invoke(self, **kw):
            self.sent.append(kw)
            return self.response
    ok = Client({"Payload": Body(json.dumps(reply()).encode())})
    assert lambda_invoke("fn", ok)({"operation": "x"})["status"] == "ok" and ok.sent[0]["FunctionName"] == "fn"
    with pytest.raises(RuntimeError):
        lambda_invoke("fn", Client({"FunctionError": "Unhandled", "Payload": Body(b"{}")}))({"operation": "x"})
# ------------------------------------------------------------------ the dead-letter queue
class FakeSqs:
    def __init__(self): self.sent = []
    def send_message(self, **kw): self.sent.append(kw)
RECORD = {"task_id": TASK, "state": "INVESTIGATING", "reason_code": "retries_exhausted", "attempts": 3, "error_type": "Retryable", "at": "2026-10-27T14:00:00Z"}
def test_a_dead_letter_is_the_schema_record_and_nothing_more():
    sqs = FakeSqs()
    SqsDeadLetters("https://queue.example/q", sqs).send(RECORD)
    assert json.loads(sqs.sent[0]["MessageBody"]) == RECORD and sqs.sent[0]["QueueUrl"] == "https://queue.example/q"
def test_a_dead_letter_with_extra_fields_is_refused_not_sent():
    sqs = FakeSqs()
    with pytest.raises(InvalidInput):
        SqsDeadLetters("https://queue.example/q", sqs).send({**RECORD, "note": "free text about a patient"})
    assert sqs.sent == []
def test_a_queue_is_required():
    with pytest.raises(ValueError):
        SqsDeadLetters("", FakeSqs())
