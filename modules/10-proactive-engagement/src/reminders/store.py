"""Idempotency records in DynamoDB. IDs only: no names, addresses or message text.

    pk = PLAN#<conversation_id>#<participant_id>   sk = PLAN   grant_id, expires_at
    pk = SEND#<schedule_name>                     sk = SEND   status (sending | sent), claimed_at, expires_at

PLAN keeps one follow-up grant per wrap-up, so a duplicate FollowUpPlanned
reuses it instead of asking module 08 again. SEND makes a reminder go out at
most once: the sender claims it before sending and marks it sent after.
"""

from __future__ import annotations

import time
from typing import Any, Optional

DAY = 86400


class ReminderStore:
    def __init__(self, table: str, client: Any = None, ttl_days: int = 10):
        if client is None:
            import boto3

            client = boto3.client("dynamodb")
        self.table = table
        self.client = client
        self.ttl_seconds = ttl_days * DAY

    def _get(self, pk: str, sk: str) -> Optional[dict]:
        return self.client.get_item(TableName=self.table, Key={"pk": {"S": pk}, "sk": {"S": sk}},
                                    ConsistentRead=True).get("Item")

    def _put_new(self, item: dict) -> bool:
        try:
            self.client.put_item(TableName=self.table, Item=item, ConditionExpression="attribute_not_exists(pk)")
            return True
        except self.client.exceptions.ConditionalCheckFailedException:
            return False

    # ------------------------------------------------------------------ plans

    def get_plan_grant(self, conversation_id: str, participant_id: str) -> Optional[str]:
        item = self._get(f"PLAN#{conversation_id}#{participant_id}", "PLAN") or {}
        return item.get("grant_id", {}).get("S")

    def save_plan_grant(self, conversation_id: str, participant_id: str, grant_id: str) -> str:
        """Record the grant; if another delivery got there first, return its grant instead."""
        pk = f"PLAN#{conversation_id}#{participant_id}"
        if self._put_new({"pk": {"S": pk}, "sk": {"S": "PLAN"}, "grant_id": {"S": grant_id},
                          "expires_at": {"N": str(int(time.time()) + self.ttl_seconds)}}):
            return grant_id
        return self.get_plan_grant(conversation_id, participant_id) or grant_id

    # ------------------------------------------------------------------ sends

    def claim_send(self, name: str, now: float, stale_after_seconds: int = 300) -> str:
        """Return 'claimed' (go ahead), 'sent' (already done) or 'unknown' (an earlier attempt may have sent it)."""
        if self._put_new({"pk": {"S": f"SEND#{name}"}, "sk": {"S": "SEND"}, "status": {"S": "sending"},
                          "claimed_at": {"N": str(int(now))}, "expires_at": {"N": str(int(now) + self.ttl_seconds)}}):
            return "claimed"
        item = self._get(f"SEND#{name}", "SEND") or {}
        if item.get("status", {}).get("S") == "sent":
            return "sent"
        # A crash between "claim" and "sent" leaves the outcome unknown. Sending
        # twice is worse than not sending, so don't retry; the dead-letter queue shows it.
        return "unknown"

    def release_send(self, name: str) -> None:
        """The send failed before reaching Genesys Cloud: let a retry claim it again."""
        self.client.delete_item(TableName=self.table, Key={"pk": {"S": f"SEND#{name}"}, "sk": {"S": "SEND"}},
                                ConditionExpression="#s = :sending", ExpressionAttributeNames={"#s": "status"},
                                ExpressionAttributeValues={":sending": {"S": "sending"}})

    def mark_sent(self, name: str) -> None:
        self.client.update_item(TableName=self.table, Key={"pk": {"S": f"SEND#{name}"}, "sk": {"S": "SEND"}},
                                UpdateExpression="SET #s = :sent", ExpressionAttributeNames={"#s": "status"},
                                ExpressionAttributeValues={":sent": {"S": "sent"}})
