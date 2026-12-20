"""The review store: one review per task, changed only by conditional writes.
A review is the human step the investigation can't skip. It records what a person decided and when,
and which version of the review they decided on. Rules it keeps, in memory and on DynamoDB alike:
- A decision applies only to the review version the reviewer was shown (`expected_version`) and only while the
  review is pending. A second approval, or a decision made on stale information, loses and changes nothing.
- A fact value is stored only for an `accept_value` decision. Rejecting, deferring or asking for more information
  never stores one. Rejecting evidence is not a negative fact.
- A decided or pending review can be invalidated (stale evidence, a changed reviewer), which raises its version.
  A new review for the same task starts from the invalidated one, so version numbers only go up and an old
  decision can never be replayed against a new review.
- The item holds IDs, enums, versions and times. The reviewer's rationale and the evidence text are in protected
  storage (documents.PacketStore records), never here.
Table layout (the task table): pk TASK#<task_id>, sk REVIEW.
"""
from __future__ import annotations
import threading
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Optional, Protocol
from .store import epoch, iso
ACTIONS = ("accept_value", "reject_candidate", "request_information", "defer")
VALUES = ("true", "false")
class StaleReview(RuntimeError):
    """The review changed since the caller read it, or it isn't pending. Nothing was written."""
@dataclass(frozen=True)
class Review:
    task_id: str
    version: int
    status: str                       # pending | decided | invalidated
    assigned_to: Optional[str]        # unused by the pipeline (reviews belong to the queue); kept so older items still read
    criterion_id: str
    policy_version: str
    candidate: str                    # supports_true | supports_false | conflicting | facts_conflict | unknown (nothing found: no evidence)
    evidence_hash: str                # a hash over the evidence references and source hashes: what the reviewer was shown
    verifier_status: str              # supported | contradicted | insufficient | uncertain | unavailable
    created_at: str
    expires_at: int
    decision_action: Optional[str] = None
    decision_value: Optional[str] = None
    decided_by: Optional[str] = None
    decided_at: Optional[str] = None
    invalid_reason: Optional[str] = None
class ReviewStore(Protocol):
    def create(self, *, task_id: str, assigned_to: Optional[str], criterion_id: str, policy_version: str, candidate: str, evidence_hash: str,
               verifier_status: str, now: datetime, ttl_seconds: int) -> Review: ...
    def get(self, task_id: str) -> Optional[Review]: ...
    def decide(self, task_id: str, *, expected_version: int, action: str, value: Optional[str], reviewer_id: str, now: datetime) -> Review: ...
    def invalidate(self, task_id: str, *, expected_version: int, reason_code: str, now: datetime) -> Review: ...
    def assign(self, task_id: str, *, expected_version: int, assigned_to: str) -> Review: ...
    def list_open(self) -> list[Review]: ...
def check_decision(action: str, value: Optional[str]) -> None:
    """A value goes with accept_value and with nothing else."""
    if action not in ACTIONS:
        raise ValueError("unknown action")
    if action == "accept_value":
        if value not in VALUES:
            raise ValueError("accept_value needs a value of true or false")
    elif value is not None:
        raise ValueError(f"{action} carries no value")
# ----------------------------------------------------------------------------- memory
class MemoryReviewStore:
    """Every check-then-write runs under one lock, so concurrent decisions behave like DynamoDB's conditional writes:
    exactly one wins (CI, December 2026)."""
    def __init__(self) -> None:
        self._reviews: dict[str, Review] = {}
        self._lock = threading.RLock()
    def create(self, *, task_id, assigned_to, criterion_id, policy_version, candidate, evidence_hash, verifier_status, now, ttl_seconds):
        with self._lock:
            return self._create(task_id, assigned_to, criterion_id, policy_version, candidate, evidence_hash, verifier_status, now,
                                ttl_seconds)
    def _create(self, task_id, assigned_to, criterion_id, policy_version, candidate, evidence_hash, verifier_status, now, ttl_seconds):
        existing = self._reviews.get(task_id)
        if existing is not None and existing.status != "invalidated":
            return existing                                             # a duplicate request: the review that exists
        version = 1 if existing is None else existing.version + 1
        review = Review(task_id, version, "pending", assigned_to, criterion_id, policy_version, candidate, evidence_hash, verifier_status,
                        iso(now), epoch(now) + int(ttl_seconds))
        self._reviews[task_id] = review
        return review
    def get(self, task_id):
        return self._reviews.get(task_id)
    def _pending(self, task_id: str, expected_version: int, allowed: tuple[str, ...] = ("pending",)) -> Review:
        review = self._reviews.get(task_id)
        if review is None or review.version != expected_version or review.status not in allowed:
            raise StaleReview(task_id)
        return review
    def decide(self, task_id, *, expected_version, action, value, reviewer_id, now):
        check_decision(action, value)
        with self._lock:
            review = self._pending(task_id, expected_version)
            self._reviews[task_id] = replace(review, version=review.version + 1, status="decided", decision_action=action,
                                             decision_value=value, decided_by=reviewer_id, decided_at=iso(now))
            return self._reviews[task_id]
    def invalidate(self, task_id, *, expected_version, reason_code, now):
        with self._lock:
            review = self._pending(task_id, expected_version, ("pending", "decided"))
            self._reviews[task_id] = replace(review, version=review.version + 1, status="invalidated", invalid_reason=reason_code)
            return self._reviews[task_id]
    def assign(self, task_id, *, expected_version, assigned_to):
        with self._lock:
            review = self._pending(task_id, expected_version)
            self._reviews[task_id] = replace(review, version=review.version + 1, assigned_to=assigned_to)
            return self._reviews[task_id]
    def list_open(self):
        return [r for r in self._reviews.values() if r.status == "pending"]
# ----------------------------------------------------------------------------- DynamoDB
class DynamoReviewStore:
    def __init__(self, table_name: str, client: Any = None):
        import boto3
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
        self.table = table_name
        self.client = client or boto3.client("dynamodb")
        self._ser, self._de = TypeSerializer(), TypeDeserializer()
    def _enc(self, item: dict) -> dict:
        return {k: self._ser.serialize(v) for k, v in item.items() if v is not None}
    def _vals(self, **values: Any) -> dict:
        return {f":{k}": self._ser.serialize(v) for k, v in values.items()}
    @staticmethod
    def _failed(exc: Exception) -> bool:
        return getattr(exc, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException"
    def _review(self, item: dict) -> Review:
        raw = {k: self._de.deserialize(v) for k, v in item.items()}
        names = set(Review.__dataclass_fields__)
        fields = {k: (int(v) if k in ("version", "expires_at") else v) for k, v in raw.items() if k in names}
        fields.setdefault("assigned_to", None)           # a review belongs to the queue: no assignee, so the item has no such attribute
        return Review(**fields)
    def get(self, task_id):
        response = self.client.get_item(TableName=self.table, Key=self._enc({"pk": f"TASK#{task_id}", "sk": "REVIEW"}), ConsistentRead=True)
        return self._review(response["Item"]) if "Item" in response else None
    def create(self, *, task_id, assigned_to, criterion_id, policy_version, candidate, evidence_hash, verifier_status, now, ttl_seconds):
        existing = self.get(task_id)
        if existing is not None and existing.status != "invalidated":
            return existing
        version = 1 if existing is None else existing.version + 1
        review = Review(task_id, version, "pending", assigned_to, criterion_id, policy_version, candidate, evidence_hash, verifier_status,
                        iso(now), epoch(now) + int(ttl_seconds))
        item = {"pk": f"TASK#{task_id}", "sk": "REVIEW", **{k: getattr(review, k) for k in Review.__dataclass_fields__}}
        try:
            if existing is None:
                self.client.put_item(TableName=self.table, Item=self._enc(item), ConditionExpression="attribute_not_exists(pk)")
            else:
                self.client.put_item(TableName=self.table, Item=self._enc(item), ConditionExpression="#v = :old AND #st = :inv",
                                     ExpressionAttributeNames={"#v": "version", "#st": "status"},
                                     ExpressionAttributeValues=self._vals(old=existing.version, inv="invalidated"))
        except Exception as exc:     # noqa: BLE001
            if not self._failed(exc):
                raise
            return self.get(task_id) or review          # someone else created it first: theirs is the review
        return review
    def _update(self, task_id: str, expected_version: int, allowed: tuple[str, ...], sets: dict[str, Any]) -> Review:
        names = {"#v": "version", "#st": "status", **{f"#{k}": k for k in sets}}
        statuses = {f":s{i}": s for i, s in enumerate(allowed)}
        expression = "SET #v = :new, " + ", ".join(f"#{k} = :{k}" for k in sets)
        try:
            self.client.update_item(
                TableName=self.table, Key=self._enc({"pk": f"TASK#{task_id}", "sk": "REVIEW"}), UpdateExpression=expression,
                ConditionExpression="attribute_exists(pk) AND #v = :old AND #st IN (" + ", ".join(statuses) + ")",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={**self._vals(new=expected_version + 1, old=expected_version, **sets),
                                           **{k: self._ser.serialize(v) for k, v in statuses.items()}})
        except Exception as exc:     # noqa: BLE001
            if self._failed(exc):
                raise StaleReview(task_id) from None
            raise
        return self.get(task_id)
    def decide(self, task_id, *, expected_version, action, value, reviewer_id, now):
        check_decision(action, value)
        sets = {"status": "decided", "decision_action": action, "decided_by": reviewer_id, "decided_at": iso(now)}
        if value is not None:
            sets["decision_value"] = value
        return self._update(task_id, expected_version, ("pending",), sets)
    def invalidate(self, task_id, *, expected_version, reason_code, now):
        return self._update(task_id, expected_version, ("pending", "decided"), {"status": "invalidated", "invalid_reason": reason_code})
    def assign(self, task_id, *, expected_version, assigned_to):
        return self._update(task_id, expected_version, ("pending",), {"assigned_to": assigned_to})
    def list_open(self):
        """A scan, fine for a demo table. A real deployment would add an index on status."""
        found, start = [], None
        while True:
            args: dict = {"TableName": self.table, "FilterExpression": "sk = :sk AND #st = :pending",
                          "ExpressionAttributeNames": {"#st": "status"},
                          "ExpressionAttributeValues": self._vals(sk="REVIEW", pending="pending")}
            if start:
                args["ExclusiveStartKey"] = start
            response = self.client.scan(**args)
            found += [self._review(item) for item in response.get("Items", [])]
            start = response.get("LastEvaluatedKey")
            if not start:
                return found
