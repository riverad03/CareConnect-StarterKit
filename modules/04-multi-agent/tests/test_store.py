"""Task store (spec 04-evidence-investigation, task 2.3): one set of tests, two implementations.
Every test runs against MemoryTaskStore and against DynamoTaskStore on a moto table, so the
in-memory version used by other tests can't drift from the real one. Self-contained (E2).
"""
from __future__ import annotations
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
import boto3
import pytest
from moto import mock_aws
from serial_client import SerialClient
from careconnect_lib.contracts import validate
from investigation import states
from investigation.schemas import schema
from investigation.store import (DynamoTaskStore, IllegalTransition, MemoryTaskStore, NotFound, StaleVersion,
                                 idempotency_key, new_task_id)
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
SUBJECT = "sk_" + "0123456789abcdef" * 2  # pragma: allowlist secret (a made-up subject key)
OTHER_SUBJECT = "sk_" + "fedcba9876543210" * 2  # pragma: allowlist secret (a made-up subject key)
SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"
@pytest.fixture(params=["memory", "dynamodb"])
def store(request, monkeypatch):
    if request.param == "memory":
        yield MemoryTaskStore()
        return
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName="investigation", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}])
        yield DynamoTaskStore("investigation", client=SerialClient(client))
def make(store, now=NOW, ttl=3600, **overrides):
    args = {"tenant": "demo", "subject_key": SUBJECT, "procedure_id": "scan", "plan_id": "plan_b",
            "criterion_id": "fact_one", "policy_version": "v1.abc"}
    args.update(overrides)
    return store.create(now=now, ttl_seconds=ttl, **args)
def move(store, task, to_state, reason="step", now=NOW, **fields):
    return store.update(task.task_id, expected_version=task.version, expected_state=task.state, to_state=to_state,
                        reason_code=reason, now=now, fields=fields or None)
def walk(store, task, *path):
    for state in path:
        task = move(store, task, state)
    return task
# ------------------------------------------------------------------ create and the idempotency key
def test_create_makes_a_received_task_with_a_creation_event(store):
    task, created = make(store)
    assert created and task.state == "RECEIVED" and task.version == 1
    assert task.task_id.startswith("tsk_") and len(task.task_id) == 36
    assert task.expires_at == int(NOW.timestamp()) + 3600
    assert store.get(task.task_id) == task
    assert store.events(task.task_id) == [{"task_id": task.task_id, "seq": 1, "at": "2026-10-27T14:00:00Z", "from_state": "NEW",
                                           "to_state": "RECEIVED", "reason_code": "created", "policy_version": "v1.abc"}]
def test_the_same_question_is_the_same_task(store):
    first, created_first = make(store)
    second, created_second = make(store)
    assert (created_first, created_second) == (True, False)
    assert second.task_id == first.task_id
    assert len(store.events(first.task_id)) == 1                  # no second creation event
@pytest.mark.parametrize("change", [{"subject_key": OTHER_SUBJECT}, {"procedure_id": "surgery"}, {"criterion_id": "fact_two"},
                                    {"policy_version": "v2.def"}, {"tenant": "other"}],
                         ids=["subject", "procedure", "criterion", "policy_version", "tenant"])
def test_any_difference_in_the_key_is_a_new_task(store, change):
    first, _ = make(store)
    second, created = make(store, **change)
    assert created and second.task_id != first.task_id
def test_the_key_lapses_when_the_task_does(store):
    first, _ = make(store, ttl=60)
    later, created = make(store, now=NOW + timedelta(seconds=61))
    assert created and later.task_id != first.task_id
def test_idempotency_key_is_stable_and_checks_its_parts():
    base = ("demo", SUBJECT, "scan", "fact_one", "v1.abc")
    assert idempotency_key(*base) == idempotency_key(*base) and len(idempotency_key(*base)) == 64
    for index in range(5):
        changed = list(base)
        changed[index] += "x"
        assert idempotency_key(*changed) != idempotency_key(*base)
    for bad in ("", "a b", "a|b", None, 7):
        with pytest.raises(ValueError):
            idempotency_key("demo", SUBJECT, bad, "fact_one", "v1")
def test_task_ids_are_unique_and_url_safe():
    ids = {new_task_id() for _ in range(200)}
    assert len(ids) == 200 and all(len(i) == 36 and i.startswith("tsk_") for i in ids)
# ------------------------------------------------------------------ moves
def test_a_legal_move_changes_state_version_and_writes_one_event(store):
    task, _ = make(store)
    moved = move(store, task, "CHECKED", reason="facts_checked", now=NOW + timedelta(seconds=5), execution_arn="arn:example")
    assert (moved.state, moved.version, moved.execution_arn) == ("CHECKED", 2, "arn:example")
    assert moved.updated_at == "2026-10-27T14:00:05Z" and moved.created_at == "2026-10-27T14:00:00Z"
    assert store.get(task.task_id) == moved
    assert [(e["seq"], e["from_state"], e["to_state"], e["reason_code"]) for e in store.events(task.task_id)] == [
        (1, "NEW", "RECEIVED", "created"), (2, "RECEIVED", "CHECKED", "facts_checked")]
def test_every_event_matches_the_event_schema_and_holds_no_text(store):
    task, _ = make(store)
    walk(store, task, "CHECKED", "QUEUED", "INVESTIGATING")
    events = store.events(task.task_id)
    assert [e["seq"] for e in events] == [1, 2, 3, 4]
    for event in events:
        validate(schema("task_event"), event)
        assert set(event) == set(schema("task_event")["properties"])
def test_an_illegal_move_is_refused_and_writes_nothing(store):
    task, _ = make(store)
    with pytest.raises(IllegalTransition):
        move(store, task, "DECIDED")                     # RECEIVED can't jump to DECIDED
    with pytest.raises(IllegalTransition):
        move(store, task, "NOT_A_STATE")
    assert store.get(task.task_id) == task and len(store.events(task.task_id)) == 1
@pytest.mark.parametrize("end", sorted(states.TERMINAL))
def test_nothing_moves_out_of_a_terminal_state(store, end):
    task, _ = make(store)
    paths = {"DECIDED": ("CHECKED", "DECIDED"), "FAILED": ("FAILED",), "NEEDS_INFO": ("CHECKED", "REVIEW_PENDING", "NEEDS_INFO"),
             "UNRESOLVED": ("CHECKED", "QUEUED", "INVESTIGATING", "UNRESOLVED"), "EXPIRED": ("CHECKED", "QUEUED", "EXPIRED")}
    done = walk(store, task, *paths[end])
    assert done.state == end
    for target in states.STATES:
        with pytest.raises(IllegalTransition):
            move(store, done, target)
def test_only_the_listed_fields_can_be_set_with_a_move(store):
    task, _ = make(store)
    for field in ({"state": "DECIDED"}, {"subject_key": OTHER_SUBJECT}, {"note": "some text"}, {"version": 9}):
        with pytest.raises(ValueError):
            move(store, task, "CHECKED", **field)
    assert store.get(task.task_id) == task
@pytest.mark.parametrize("reason", ["", "Has Spaces", "x" * 41, "CAPS", "digits1"])
def test_reason_codes_are_codes_not_sentences(store, reason):
    task, _ = make(store)
    with pytest.raises(ValueError):
        move(store, task, "CHECKED", reason=reason)
def test_a_missing_task(store):
    assert store.get("tsk_" + "Z" * 32) is None
    with pytest.raises(NotFound):
        store.update("tsk_" + "Z" * 32, expected_version=1, expected_state="RECEIVED", to_state="CHECKED", reason_code="x",
                     now=NOW)
    with pytest.raises(NotFound):
        store.acquire_lease("tsk_" + "Z" * 32, "worker", NOW, 30)
# ------------------------------------------------------------------ one winner (T10)
def test_a_second_writer_with_the_old_version_loses_and_changes_nothing(store):
    task, _ = make(store)
    winner = move(store, task, "CHECKED", reason="winner")
    with pytest.raises(StaleVersion):
        move(store, task, "FAILED", reason="loser")      # same expected version and state as the winner had
    assert store.get(task.task_id) == winner
    assert [e["reason_code"] for e in store.events(task.task_id)] == ["created", "winner"]
def test_a_wrong_expected_state_loses(store):
    task, _ = make(store)
    with pytest.raises(StaleVersion):
        store.update(task.task_id, expected_version=1, expected_state="CHECKED", to_state="QUEUED", reason_code="x", now=NOW)
    assert store.get(task.task_id) == task
def test_a_replayed_move_is_a_no_op(store):
    task, _ = make(store)
    move(store, task, "CHECKED")
    with pytest.raises(StaleVersion):
        move(store, task, "CHECKED")                     # duplicate delivery of the same message
    assert len(store.events(task.task_id)) == 2
def test_racing_workers_produce_exactly_one_committed_move(store):
    task, _ = make(store)
    results = []
    def attempt(target):
        try:
            results.append(("ok", move(store, task, target, reason=target.lower())))
        except StaleVersion:
            results.append(("lost", None))
    threads = [threading.Thread(target=attempt, args=("CHECKED" if i % 2 else "FAILED",)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r[0] for r in results) == ["lost"] * 7 + ["ok"]
    assert len(store.events(task.task_id)) == 2 and store.get(task.task_id).version == 2
# ------------------------------------------------------------------ the key is freed only by ends that aren't an answer
@pytest.mark.parametrize("end,path", [("UNRESOLVED", ("CHECKED", "QUEUED", "INVESTIGATING", "UNRESOLVED")),
                                      ("NEEDS_INFO", ("CHECKED", "REVIEW_PENDING", "NEEDS_INFO")),
                                      ("EXPIRED", ("CHECKED", "QUEUED", "EXPIRED")), ("FAILED", ("FAILED",))])
def test_an_end_that_is_not_an_answer_frees_the_question(store, end, path):
    task, _ = make(store)
    assert walk(store, task, *path).state == end
    again, created = make(store)
    assert created and again.task_id != task.task_id
def test_a_decided_task_keeps_the_key_so_the_answer_is_found_again(store):
    task, _ = make(store)
    done = walk(store, task, "CHECKED", "DECIDED")
    again, created = make(store)
    assert not created and again == done
def test_a_task_in_flight_keeps_the_key(store):
    task, _ = make(store)
    walk(store, task, "CHECKED", "QUEUED", "INVESTIGATING")
    again, created = make(store)
    assert not created and again.task_id == task.task_id
# ------------------------------------------------------------------ leases (worker recovery)
def test_a_lease_is_held_by_one_worker_until_it_runs_out(store):
    task, _ = make(store)
    assert store.acquire_lease(task.task_id, "worker_a", NOW, 30) is True
    assert store.acquire_lease(task.task_id, "worker_b", NOW + timedelta(seconds=10), 30) is False
    assert store.acquire_lease(task.task_id, "worker_a", NOW + timedelta(seconds=10), 30) is True      # the owner renews
    assert store.acquire_lease(task.task_id, "worker_b", NOW + timedelta(seconds=39), 30) is False     # renewed to +40
    assert store.acquire_lease(task.task_id, "worker_b", NOW + timedelta(seconds=41), 30) is True      # expired: taken over
    held = store.get(task.task_id)
    assert held.lease_owner == "worker_b" and held.lease_until == int(NOW.timestamp()) + 71
def test_releasing_a_lease(store):
    task, _ = make(store)
    store.acquire_lease(task.task_id, "worker_a", NOW, 30)
    store.release_lease(task.task_id, "worker_b")                       # not the owner: nothing happens
    assert store.get(task.task_id).lease_owner == "worker_a"
    store.release_lease(task.task_id, "worker_a")
    assert store.get(task.task_id).lease_owner is None
    assert store.acquire_lease(task.task_id, "worker_b", NOW, 30) is True
def test_a_lease_is_not_a_state_change(store):
    task, _ = make(store)
    store.acquire_lease(task.task_id, "worker_a", NOW, 30)
    leased = store.get(task.task_id)
    assert (leased.version, leased.state) == (1, "RECEIVED") and len(store.events(task.task_id)) == 1
    assert move(store, leased, "CHECKED").version == 2                  # a move still works while leased
# ------------------------------------------------------------------ schema examples
def test_event_examples_match_the_schema():
    for path in sorted((SCHEMAS / "examples").glob("task_event.*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if ".invalid." in path.name:
            with pytest.raises(Exception):
                validate(schema("task_event"), payload)
        else:
            validate(schema("task_event"), payload)
def test_the_state_table_is_closed_and_complete():
    assert set(states.TRANSITIONS) == set(states.STATES)
    assert all(targets <= set(states.STATES) for targets in states.TRANSITIONS.values())
    assert all(not states.TRANSITIONS[s] for s in states.TERMINAL)
    assert states.OPEN_ENDS < states.TERMINAL and "DECIDED" not in states.OPEN_ENDS
    assert states.allowed("CHECKED", "QUEUED") and not states.allowed("QUEUED", "DECIDED")
