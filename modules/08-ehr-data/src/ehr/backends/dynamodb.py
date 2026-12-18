"""DynamoDB backend: FHIR-shaped records in one table (the default, low idle cost).

Item layout (pk / sk):
    PATIENT#<patient_id>      RES#<Type>#<id>     FHIR resource as JSON text
    PATIENT#<patient_id>      LOOKUPREF[#profile] the patient's current lookup key (per verification profile)
    PATIENT#<patient_id>      GUARD#<guard>       blocks a duplicate pending change
    LOOKUP#<hash>             PATIENT#<id>        verification lookup (hashed factors)
    SESSION#<patient_ref>     SESSION             verification session (TTL)
    CONFIRM#<confirmation_id> CONFIRM             pending change (TTL)
    SLOTS#<service_id>        <start_utc>         booked appointment slot

TTL deletion can lag by up to 48 hours, so reads check expires_at themselves.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Optional

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from .base import ChangeRejected

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


def _ser(item: dict) -> dict:
    return {k: _serializer.serialize(v) for k, v in item.items()}


def _de(item: dict) -> dict:
    return {k: _deserializer.deserialize(v) for k, v in item.items()}


def resource_item(patient_id: str, resource: dict) -> dict:
    """The table item for one FHIR resource. Also used by the loader."""
    item = {
        "pk": f"PATIENT#{patient_id}",
        "sk": f"RES#{resource['resourceType']}#{resource['id']}",
        "rtype": resource["resourceType"],
        "resource_json": json.dumps(resource, separators=(",", ":"), sort_keys=True),
    }
    if resource.get("status"):
        item["status"] = resource["status"]
    return item


class DynamoDbBackend:
    def __init__(self, table_name: str, client: Any = None):
        self.table = table_name
        self.client = client or boto3.client("dynamodb")

    # ------------------------------------------------------------ low level

    def _get(self, pk: str, sk: str) -> Optional[dict]:
        response = self.client.get_item(TableName=self.table, Key=_ser({"pk": pk, "sk": sk}), ConsistentRead=True)
        return _de(response["Item"]) if "Item" in response else None

    def _query(self, pk: str, sk_prefix: Optional[str] = None, between: Optional[tuple[str, str]] = None) -> list[dict]:
        expression, values = "pk = :pk", {":pk": pk}
        if sk_prefix:
            expression += " AND begins_with(sk, :prefix)"
            values[":prefix"] = sk_prefix
        elif between:
            expression += " AND sk BETWEEN :lo AND :hi"
            values[":lo"], values[":hi"] = between
        items, kwargs = [], {}
        while True:
            response = self.client.query(
                TableName=self.table, KeyConditionExpression=expression,
                ExpressionAttributeValues=_ser(values), ConsistentRead=True, **kwargs,
            )
            items.extend(_de(i) for i in response.get("Items", []))
            if "LastEvaluatedKey" not in response:
                return items
            kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    def put(self, item: dict) -> None:
        self.client.put_item(TableName=self.table, Item=_ser(item))

    def delete(self, pk: str, sk: str) -> None:
        self.client.delete_item(TableName=self.table, Key=_ser({"pk": pk, "sk": sk}))

    def batch_put(self, items: Iterable[dict]) -> int:
        """Write items 25 at a time, retrying unprocessed ones. Returns the count."""
        batch, count = [], 0
        for item in items:
            batch.append({"PutRequest": {"Item": _ser(item)}})
            if len(batch) == 25:
                count += self._flush(batch)
                batch = []
        if batch:
            count += self._flush(batch)
        return count

    def _flush(self, batch: list[dict]) -> int:
        pending = {self.table: batch}
        for _ in range(8):
            response = self.client.batch_write_item(RequestItems=pending)
            pending = response.get("UnprocessedItems") or {}
            if not pending:
                return len(batch)
        raise RuntimeError("DynamoDB kept returning unprocessed items")

    def lookup_refs(self) -> list[dict]:
        """Loader only: every patient's LOOKUPREF items, one per verification profile. Scans the table."""
        items, kwargs = [], {}
        while True:
            response = self.client.scan(
                TableName=self.table, FilterExpression="begins_with(sk, :ref)",
                ExpressionAttributeValues=_ser({":ref": "LOOKUPREF"}), ConsistentRead=True, **kwargs,
            )
            items.extend(_de(i) for i in response.get("Items", []))
            if "LastEvaluatedKey" not in response:
                return items
            kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]

    # ------------------------------------------------------------ verification

    def find_candidates(self, lookup_key: str) -> list[dict]:
        return [
            {"patient_id": i["sk"].split("#", 1)[1], "disambiguation": i.get("disambiguation", {})}
            for i in self._query(lookup_key)
        ]

    def create_session(self, patient_ref: str, patient_id: str, expires_at: int) -> None:
        self.put({"pk": f"SESSION#{patient_ref}", "sk": "SESSION", "patient_id": patient_id, "expires_at": expires_at})

    def get_session(self, patient_ref: str, now: int) -> Optional[str]:
        item = self._get(f"SESSION#{patient_ref}", "SESSION")
        if not item or int(item["expires_at"]) <= now:
            return None
        return item["patient_id"]

    # ------------------------------------------------------------ follow-up grants

    def put_grant(self, grant_id: str, patient_id: str, expires_at: int) -> None:
        self.put({"pk": f"GRANT#{grant_id}", "sk": "GRANT", "patient_id": patient_id, "expires_at": expires_at})

    def get_grant(self, grant_id: str, now: int) -> Optional[str]:
        item = self._get(f"GRANT#{grant_id}", "GRANT")
        if not item or int(item["expires_at"]) <= now:
            return None
        return item["patient_id"]

    # ------------------------------------------------------------ subject index (module 04)
    def put_subject(self, subject_key: str, patient_id: str) -> None:
        self.put({"pk": f"SUBJECT#{subject_key}", "sk": "SUBJECT", "patient_id": patient_id})
    def get_subject(self, subject_key: str) -> Optional[str]:
        item = self._get(f"SUBJECT#{subject_key}", "SUBJECT")
        return item["patient_id"] if item else None
    # ------------------------------------------------------------ records

    def get_resource(self, patient_id: str, resource_type: str, resource_id: str) -> Optional[dict]:
        item = self._get(f"PATIENT#{patient_id}", f"RES#{resource_type}#{resource_id}")
        return json.loads(item["resource_json"]) if item else None

    def list_resources(self, patient_id: str, resource_type: str) -> list[dict]:
        return [json.loads(i["resource_json"]) for i in self._query(f"PATIENT#{patient_id}", f"RES#{resource_type}#")]

    def has_guard(self, patient_id: str, guard: str) -> bool:
        return self._get(f"PATIENT#{patient_id}", f"GUARD#{guard}") is not None

    def put_check(self, patient_ref: str, procedure_id: str, determination: str, expires_at: int) -> None:
        self.put({"pk": f"PACHECK#{patient_ref}", "sk": procedure_id, "determination": determination,
                  "expires_at": expires_at})

    def get_check(self, patient_ref: str, procedure_id: str, now: int) -> Optional[str]:
        item = self._get(f"PACHECK#{patient_ref}", procedure_id)
        return item["determination"] if item and int(item.get("expires_at", 0)) > now else None

    def update_record(self, patient_id: str, resource: dict) -> None:
        # Only an existing record: this never creates one outside a confirmed change.
        self.client.put_item(TableName=self.table, Item=_ser(resource_item(patient_id, resource)),
                             ConditionExpression="attribute_exists(pk)")

    # ------------------------------------------------------------ scheduling

    def booked_starts(self, service_id: str, start_utc: str, end_utc: str) -> set[str]:
        return {i["sk"] for i in self._query(f"SLOTS#{service_id}", between=(start_utc, end_utc))}

    # ------------------------------------------------------------ two-step changes

    def put_confirmation(self, confirmation_id: str, patient_ref: str, change: dict, expires_at: int) -> None:
        self.put({
            "pk": f"CONFIRM#{confirmation_id}", "sk": "CONFIRM", "patient_ref": patient_ref,
            "change_json": json.dumps(change, sort_keys=True), "expires_at": expires_at,
        })

    def get_confirmation(self, confirmation_id: str, patient_ref: str, now: int) -> Optional[dict]:
        item = self._get(f"CONFIRM#{confirmation_id}", "CONFIRM")
        if not item or item.get("patient_ref") != patient_ref or int(item["expires_at"]) <= now:
            return None
        return json.loads(item["change_json"])

    def write_records(self, patient_id: str, resources: list[dict]) -> int:
        """Loader: write the patient's records as table items."""
        return self.batch_put(resource_item(patient_id, r) for r in resources)

    # ------------------------------------------------------------ outbox (FHIR backends)

    def get_outbox(self, confirmation_id: str, patient_ref: str) -> Optional[dict]:
        """The record a committed confirmation still has to write to the FHIR store, if any."""
        item = self._get(f"OUTBOX#{confirmation_id}", "OUTBOX")
        if not item or item.get("patient_ref") != patient_ref:
            return None
        return json.loads(item["resource_json"])

    def delete_outbox(self, confirmation_id: str) -> None:
        self.delete(f"OUTBOX#{confirmation_id}", "OUTBOX")

    def resume_change(self, confirmation_id: str, patient_ref: str) -> Optional[str]:
        # Records live in this table, written in the same transaction as the commit.
        return None

    def apply_change(self, confirmation_id: str, patient_ref: str, now: int, patient_id: str,
                     resource: dict, guard: Optional[str] = None, slot: Optional[tuple[str, str]] = None,
                     record_target: str = "table") -> None:
        # One transaction: the confirmation is consumed only if the record is written
        # (record_target "table") or queued for the FHIR store (record_target "outbox"),
        # and either happens only if the confirmation is still valid.
        if record_target == "table":
            record = resource_item(patient_id, resource)
        elif record_target == "outbox":
            record = {"pk": f"OUTBOX#{confirmation_id}", "sk": "OUTBOX", "patient_ref": patient_ref,
                      "patient_id": patient_id, "resource_json": json.dumps(resource, separators=(",", ":"), sort_keys=True),
                      "expires_at": now + 86400}
        else:
            raise ValueError("record_target must be table or outbox")
        items: list[dict] = [{
            "Delete": {
                "TableName": self.table,
                "Key": _ser({"pk": f"CONFIRM#{confirmation_id}", "sk": "CONFIRM"}),
                "ConditionExpression": "attribute_exists(pk) AND patient_ref = :ref AND expires_at > :now",
                "ExpressionAttributeValues": _ser({":ref": patient_ref, ":now": now}),
            }
        }, {
            "Put": {
                "TableName": self.table,
                "Item": _ser(record),
                "ConditionExpression": "attribute_not_exists(pk)",
            }
        }]
        reasons = ["invalid_confirmation", "invalid_confirmation"]
        if guard:
            items.append({"Put": {
                "TableName": self.table,
                "Item": _ser({"pk": f"PATIENT#{patient_id}", "sk": f"GUARD#{guard}", "record_id": resource["id"]}),
                "ConditionExpression": "attribute_not_exists(pk)",
            }})
            reasons.append("already_requested")
        if slot:
            service_id, start_utc = slot
            items.append({"Put": {
                "TableName": self.table,
                "Item": _ser({"pk": f"SLOTS#{service_id}", "sk": start_utc, "patient_id": patient_id, "record_id": resource["id"]}),
                "ConditionExpression": "attribute_not_exists(pk)",
            }})
            reasons.append("slot_taken")

        try:
            self.client.transact_write_items(TransactItems=items)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            cancellations = exc.response.get("CancellationReasons") or []
            for index, reason in enumerate(cancellations):
                if reason.get("Code") == "ConditionalCheckFailed" and index < len(reasons):
                    raise ChangeRejected(reasons[index]) from None
            raise ChangeRejected("invalid_confirmation") from None
