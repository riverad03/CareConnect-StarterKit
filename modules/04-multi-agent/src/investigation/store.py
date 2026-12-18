"""Durable task state: tasks, the idempotency record and the append-only event log.
Two implementations of one interface. MemoryTaskStore runs the logic in plain Python for
tests and the local simulator. DynamoTaskStore is the same behavior on one DynamoDB table.
The shared tests (tests/test_store.py) run against both, so they can't drift.
The rules both keep:
- A task moves only by `update`, which is conditional on the task's current version AND
  state, so two workers, a duplicate delivery or a replay can't both win. The loser gets
  StaleVersion and changes nothing.
- A state change and its event are one atomic write. A task never moves without an event,
  and an event never exists without its move. The event's seq is the task's new version, so
  a replay can't write a second event for the same move.
- Only moves in states.TRANSITIONS are allowed. Nothing leaves a terminal state.
- One live task per idempotency key (tenant, subject, procedure, criterion, policy version).
  A second `create` returns the existing task. Ends that aren't an answer free the key, so
  the question can be asked again.
- Events hold IDs, states, reason codes and versions. Never text.
Table layout (one table, pk and sk like module 08's):
    TASK#<task_id>   TASK         the task
    TASK#<task_id>   EVT#<seq>    one event per change (seq zero-padded)
    IDEM#<key>       IDEM         the key's holder, with a TTL
"""
from __future__ import annotations
import hashlib
import re
import secrets
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Optional, Protocol
from careconnect_lib.contracts import validate
from . import states
from .schemas import schema
_REASON = re.compile(r"^[a-z_]{1,40}$")
_ID_PART = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
UPDATABLE_FIELDS = frozenset({"execution_arn"})
class NotFound(LookupError):
    """No such task."""
class StaleVersion(RuntimeError):
    """The task changed since the caller read it (a different version or state). Nothing was written."""
class IllegalTransition(ValueError):
    """The move isn't in states.TRANSITIONS."""
@dataclass(frozen=True)
class Task:
    task_id: str
    idem_key: str
    tenant: str
    subject_key: str
    procedure_id: str
    plan_id: str
    criterion_id: str
    policy_version: str
    state: str
    version: int
    created_at: str
    updated_at: str
    expires_at: int                      # epoch seconds; also the DynamoDB TTL
    lease_owner: Optional[str] = None
    lease_until: Optional[int] = None    # epoch seconds
    execution_arn: Optional[str] = None
def idempotency_key(tenant: str, subject_key: str, procedure_id: str, criterion_id: str, policy_version: str) -> str:
    """The same question about the same subject under the same rules version is the same task."""
    for part in (tenant, subject_key, procedure_id, criterion_id, policy_version):
        if not isinstance(part, str) or not _ID_PART.match(part):
            raise ValueError("an idempotency key part is missing or not an identifier")
    return hashlib.sha256("|".join((tenant, subject_key, procedure_id, criterion_id, policy_version)).encode()).hexdigest()
def new_task_id() -> str:
    return "tsk_" + secrets.token_urlsafe(24)       # 24 bytes -> 32 characters
def iso(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def epoch(now: datetime) -> int:
    return int(now.timestamp())
def _event(task_id: str, seq: int, at: str, from_state: str, to_state: str, reason_code: str, policy_version: str) -> dict:
    event = {"task_id": task_id, "seq": seq, "at": at, "from_state": from_state, "to_state": to_state,
             "reason_code": reason_code, "policy_version": policy_version}
    validate(schema("task_event"), event)
    return event
def _check_update(expected_state: str, to_state: str, reason_code: str, fields: dict) -> None:
    if to_state not in states.STATES or expected_state not in states.STATES:
        raise IllegalTransition("unknown state")
    if not states.allowed(expected_state, to_state):
        raise IllegalTransition(f"{expected_state} can't move to {to_state}")
    if not _REASON.match(reason_code or ""):
        raise ValueError("reason_code must be lowercase letters and underscores")
    if set(fields) - UPDATABLE_FIELDS:
        raise ValueError("only " + ", ".join(sorted(UPDATABLE_FIELDS)) + " can be set with a move")
class TaskStore(Protocol):
    def create(self, *, tenant: str, subject_key: str, procedure_id: str, plan_id: str, criterion_id: str,
               policy_version: str, now: datetime, ttl_seconds: int) -> tuple[Task, bool]: ...
    def get(self, task_id: str) -> Optional[Task]: ...
    def update(self, task_id: str, *, expected_version: int, expected_state: str, to_state: str, reason_code: str,
               now: datetime, fields: Optional[dict] = None) -> Task: ...
    def acquire_lease(self, task_id: str, owner: str, now: datetime, seconds: int) -> bool: ...
    def release_lease(self, task_id: str, owner: str) -> None: ...
    def events(self, task_id: str) -> list[dict]: ...
# ----------------------------------------------------------------------------- in memory
class MemoryTaskStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()          # stands in for DynamoDB's conditional writes
        self._tasks: dict[str, Task] = {}
        self._idem: dict[str, tuple[str, int]] = {}      # key -> (task_id, expires_at)
        self._events: dict[str, list[dict]] = {}
    def create(self, *, tenant, subject_key, procedure_id, plan_id, criterion_id, policy_version, now, ttl_seconds):
        key = idempotency_key(tenant, subject_key, procedure_id, criterion_id, policy_version)
        with self._lock:
            held = self._idem.get(key)
            if held and held[1] >= epoch(now) and held[0] in self._tasks:
                return self._tasks[held[0]], False
            task_id = new_task_id()
            expires = epoch(now) + int(ttl_seconds)
            task = Task(task_id, key, tenant, subject_key, procedure_id, plan_id, criterion_id, policy_version,
                        "RECEIVED", 1, iso(now), iso(now), expires)
            self._tasks[task_id] = task
            self._idem[key] = (task_id, expires)
            self._events[task_id] = [_event(task_id, 1, iso(now), "NEW", "RECEIVED", "created", policy_version)]
            return task, True
    def get(self, task_id):
        return self._tasks.get(task_id)
    def update(self, task_id, *, expected_version, expected_state, to_state, reason_code, now, fields=None):
        fields = fields or {}
        _check_update(expected_state, to_state, reason_code, fields)
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise NotFound(task_id)
            if task.version != expected_version or task.state != expected_state:
                raise StaleVersion(task_id)
            moved = replace(task, state=to_state, version=task.version + 1, updated_at=iso(now), **fields)
            event = _event(task_id, moved.version, iso(now), task.state, to_state, reason_code, task.policy_version)
            self._tasks[task_id] = moved
            self._events[task_id].append(event)
            if to_state in states.OPEN_ENDS and self._idem.get(task.idem_key, (None,))[0] == task_id:
                del self._idem[task.idem_key]
            return moved
    def acquire_lease(self, task_id, owner, now, seconds):
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise NotFound(task_id)
            if task.lease_until is not None and task.lease_until >= epoch(now) and task.lease_owner != owner:
                return False
            self._tasks[task_id] = replace(task, lease_owner=owner, lease_until=epoch(now) + int(seconds))
            return True
    def release_lease(self, task_id, owner):
        with self._lock:
            task = self._tasks.get(task_id)
            if task is not None and task.lease_owner == owner:
                self._tasks[task_id] = replace(task, lease_owner=None, lease_until=None)
    def events(self, task_id):
        return [dict(e) for e in self._events.get(task_id, [])]
# ----------------------------------------------------------------------------- DynamoDB
class DynamoTaskStore:
    def __init__(self, table_name: str, client: Any = None):
        import boto3
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
        self.table = table_name
        self.client = client or boto3.client("dynamodb")
        self._ser, self._de = TypeSerializer(), TypeDeserializer()
    # -- encoding
    def _enc(self, item: dict) -> dict:
        return {k: self._ser.serialize(v) for k, v in item.items() if v is not None}
    def _dec(self, item: dict) -> dict:
        out = {k: self._de.deserialize(v) for k, v in item.items()}
        return {k: (int(v) if hasattr(v, "as_integer_ratio") and not isinstance(v, (int, float)) else v) for k, v in out.items()}
    @staticmethod
    def _task_from(item: dict) -> Task:
        names = {f for f in Task.__dataclass_fields__}
        return Task(**{k: v for k, v in item.items() if k in names})
    def _vals(self, **values: Any) -> dict:
        return {f":{k}": self._ser.serialize(v) for k, v in values.items()}
    def _cancelled(self, exc: Exception) -> bool:
        return getattr(exc, "response", {}).get("Error", {}).get("Code") == "TransactionCanceledException"
    # -- the interface
    def create(self, *, tenant, subject_key, procedure_id, plan_id, criterion_id, policy_version, now, ttl_seconds):
        key = idempotency_key(tenant, subject_key, procedure_id, criterion_id, policy_version)
        task_id, expires = new_task_id(), epoch(now) + int(ttl_seconds)
        task = Task(task_id, key, tenant, subject_key, procedure_id, plan_id, criterion_id, policy_version,
                    "RECEIVED", 1, iso(now), iso(now), expires)
        event = _event(task_id, 1, iso(now), "NEW", "RECEIVED", "created", policy_version)
        item = {"pk": f"TASK#{task_id}", "sk": "TASK", **{k: getattr(task, k) for k in Task.__dataclass_fields__}}
        try:
            self.client.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.table, "Item": self._enc(item), "ConditionExpression": "attribute_not_exists(pk)"}},
                {"Put": {"TableName": self.table, "ConditionExpression": "attribute_not_exists(pk) OR expires_at < :now",
                         "ExpressionAttributeValues": self._vals(now=epoch(now)),
                         "Item": self._enc({"pk": f"IDEM#{key}", "sk": "IDEM", "task_id": task_id, "expires_at": expires})}},
                {"Put": {"TableName": self.table, "Item": self._enc(self._event_item(event)),
                         "ConditionExpression": "attribute_not_exists(pk)"}},
            ])
            return task, True
        except Exception as exc:     # noqa: BLE001 - only a cancelled transaction is expected
            if not self._cancelled(exc):
                raise
        held = self._get_item(f"IDEM#{key}", "IDEM")
        existing = self.get(held["task_id"]) if held else None
        if existing is None:
            raise StaleVersion("the idempotency record changed while creating; try again")
        return existing, False
    def get(self, task_id):
        item = self._get_item(f"TASK#{task_id}", "TASK")
        return self._task_from(item) if item else None
    def update(self, task_id, *, expected_version, expected_state, to_state, reason_code, now, fields=None):
        fields = fields or {}
        _check_update(expected_state, to_state, reason_code, fields)
        new_version = expected_version + 1
        sets = ["#st = :to", "version = :new", "updated_at = :at"] + [f"{name} = :f_{name}" for name in fields]
        values = {"to": to_state, "new": new_version, "at": iso(now), "old": expected_version, "from": expected_state,
                  **{f"f_{name}": value for name, value in fields.items()}}
        task = self.get(task_id)
        if task is None:
            raise NotFound(task_id)
        event = _event(task_id, new_version, iso(now), expected_state, to_state, reason_code, task.policy_version)
        operations = [
            {"Update": {"TableName": self.table, "Key": self._enc({"pk": f"TASK#{task_id}", "sk": "TASK"}),
                        "UpdateExpression": "SET " + ", ".join(sets), "ConditionExpression": "version = :old AND #st = :from",
                        "ExpressionAttributeNames": {"#st": "state"}, "ExpressionAttributeValues": self._vals(**values)}},
            {"Put": {"TableName": self.table, "Item": self._enc(self._event_item(event)), "ConditionExpression": "attribute_not_exists(pk)"}},
        ]
        if to_state in states.OPEN_ENDS:
            operations.append({"Delete": {"TableName": self.table, "Key": self._enc({"pk": f"IDEM#{task.idem_key}", "sk": "IDEM"}),
                                          "ConditionExpression": "attribute_not_exists(pk) OR task_id = :t",
                                          "ExpressionAttributeValues": self._vals(t=task_id)}})
        try:
            self.client.transact_write_items(TransactItems=operations)
        except Exception as exc:     # noqa: BLE001
            if not self._cancelled(exc):
                raise
            raise StaleVersion(task_id) from None
        return self.get(task_id)
    def acquire_lease(self, task_id, owner, now, seconds):
        try:
            self.client.update_item(
                TableName=self.table, Key=self._enc({"pk": f"TASK#{task_id}", "sk": "TASK"}),
                UpdateExpression="SET lease_owner = :o, lease_until = :u",
                ConditionExpression="attribute_exists(pk) AND (attribute_not_exists(lease_until) OR lease_until < :now OR lease_owner = :o)",
                ExpressionAttributeValues=self._vals(o=owner, u=epoch(now) + int(seconds), now=epoch(now)))
            return True
        except Exception as exc:     # noqa: BLE001
            if getattr(exc, "response", {}).get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
        if self.get(task_id) is None:
            raise NotFound(task_id)
        return False
    def release_lease(self, task_id, owner):
        try:
            self.client.update_item(
                TableName=self.table, Key=self._enc({"pk": f"TASK#{task_id}", "sk": "TASK"}),
                UpdateExpression="REMOVE lease_owner, lease_until", ConditionExpression="lease_owner = :o",
                ExpressionAttributeValues=self._vals(o=owner))
        except Exception as exc:     # noqa: BLE001
            if getattr(exc, "response", {}).get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
    def events(self, task_id):
        response = self.client.query(TableName=self.table, ConsistentRead=True,
                                     KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
                                     ExpressionAttributeValues=self._vals(pk=f"TASK#{task_id}", p="EVT#"))
        found = [self._dec(i) for i in response.get("Items", [])]
        return sorted(({k: v for k, v in i.items() if k not in ("pk", "sk")} for i in found), key=lambda e: e["seq"])
    # -- helpers
    @staticmethod
    def _event_item(event: dict) -> dict:
        return {"pk": f"TASK#{event['task_id']}", "sk": f"EVT#{event['seq']:08d}", **event}
    def _get_item(self, pk: str, sk: str) -> Optional[dict]:
        response = self.client.get_item(TableName=self.table, Key=self._enc({"pk": pk, "sk": sk}), ConsistentRead=True)
        return self._dec(response["Item"]) if "Item" in response else None
