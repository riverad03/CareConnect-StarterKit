"""Idempotency records in DynamoDB.

One item per wrap-up and one per planned task:

    pk = WRAPUP#<conversation_id>#<participant_id>
    sk = WRAPUP            status (in_progress | done), published_at, expires_at
    sk = TASK#<task_id>    status (creating | created), workitem_id, expires_at

A wrap-up is claimed with a conditional put, so two deliveries of the same
event can't both start from scratch. Task items let a retry see which
workitems already exist. Items expire (DynamoDB TTL) after a few days.
"""

from __future__ import annotations

import time
from typing import Any, Optional


def _pk(conversation_id: str, participant_id: str) -> str:
    return f"WRAPUP#{conversation_id}#{participant_id}"


class FollowupStore:
    def __init__(self, table: str, client: Any = None, ttl_days: int = 7):
        if client is None:
            import boto3

            client = boto3.client("dynamodb")
        self.table = table
        self.client = client
        self.ttl_seconds = ttl_days * 86400

    def _expires(self) -> dict:
        return {"N": str(int(time.time()) + self.ttl_seconds)}

    def _conditional_put(self, item: dict) -> bool:
        """Put the item if its key is new. Returns False if it already existed."""
        try:
            self.client.put_item(TableName=self.table, Item=item,
                                 ConditionExpression="attribute_not_exists(pk)")
            return True
        except self.client.exceptions.ConditionalCheckFailedException:
            return False

    def _get(self, pk: str, sk: str) -> Optional[dict]:
        return self.client.get_item(TableName=self.table, Key={"pk": {"S": pk}, "sk": {"S": sk}},
                                    ConsistentRead=True).get("Item")

    # ------------------------------------------------------------------ wrap-up

    def claim(self, conversation_id: str, participant_id: str) -> str:
        """Return 'new', 'in_progress' (a retry of unfinished work) or 'done' (a duplicate)."""
        pk = _pk(conversation_id, participant_id)
        if self._conditional_put({"pk": {"S": pk}, "sk": {"S": "WRAPUP"}, "status": {"S": "in_progress"},
                                  "expires_at": self._expires()}):
            return "new"
        item = self._get(pk, "WRAPUP") or {}
        return item.get("status", {}).get("S", "in_progress")

    def is_published(self, conversation_id: str, participant_id: str) -> bool:
        item = self._get(_pk(conversation_id, participant_id), "WRAPUP") or {}
        return "published_at" in item

    def mark_published(self, conversation_id: str, participant_id: str, at: str) -> None:
        self.client.update_item(
            TableName=self.table, Key={"pk": {"S": _pk(conversation_id, participant_id)}, "sk": {"S": "WRAPUP"}},
            UpdateExpression="SET published_at = :t", ExpressionAttributeValues={":t": {"S": at}},
        )

    def mark_done(self, conversation_id: str, participant_id: str) -> None:
        self.client.update_item(
            TableName=self.table, Key={"pk": {"S": _pk(conversation_id, participant_id)}, "sk": {"S": "WRAPUP"}},
            UpdateExpression="SET #s = :done", ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":done": {"S": "done"}},
        )

    # ------------------------------------------------------------------ tasks

    def begin_task(self, conversation_id: str, participant_id: str, task_id: str) -> tuple[str, Optional[str]]:
        """Return ('new', None), ('creating', None) after a crash, or ('created', workitem_id)."""
        pk, sk = _pk(conversation_id, participant_id), f"TASK#{task_id}"
        if self._conditional_put({"pk": {"S": pk}, "sk": {"S": sk}, "status": {"S": "creating"},
                                  "expires_at": self._expires()}):
            return "new", None
        item = self._get(pk, sk) or {}
        workitem_id = item.get("workitem_id", {}).get("S")
        return ("created", workitem_id) if workitem_id else ("creating", None)

    def finish_task(self, conversation_id: str, participant_id: str, task_id: str, workitem_id: str) -> None:
        self.client.update_item(
            TableName=self.table,
            Key={"pk": {"S": _pk(conversation_id, participant_id)}, "sk": {"S": f"TASK#{task_id}"}},
            UpdateExpression="SET #s = :c, workitem_id = :w", ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":c": {"S": "created"}, ":w": {"S": workitem_id}},
        )
