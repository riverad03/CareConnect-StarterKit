"""The transcript table. Text and insights live here (customer-managed key, 24-hour TTL), never on an event bus.

    pk = CALL#<conversation_id>  sk = META                         started_at, ended_at, utterances, sentiment sums
    pk = CALL#<conversation_id>  sk = UTT#<offset_ms:010d>#<id>     channel, text, confidence, sentiment, entities, published
    pk = CONV#<conversation_id>  sk = META                         careconnect (bool), recheck_at (only when false)

Sentiment is kept as running sums (atomic ADD), so concurrent invocations for
the same call can't lose an update. The average is computed on read.
"""

from __future__ import annotations

import json
import time
from decimal import Decimal
from typing import Any, Optional

SENTIMENT_KEYS = ("positive", "negative", "neutral", "mixed")


def _n(value: float) -> dict:
    return {"N": str(Decimal(str(round(value, 4))))}


class TranscriptStore:
    def __init__(self, table: str, client: Any = None, ttl_hours: int = 24, clock=time.time,
                 negative_recheck_seconds: int = 5):
        if client is None:
            import boto3

            client = boto3.client("dynamodb")
        self.table = table
        self.client = client
        self.ttl_seconds = ttl_hours * 3600
        self.clock = clock
        self.negative_recheck_seconds = negative_recheck_seconds

    def _expires(self) -> dict:
        return {"N": str(int(self.clock()) + self.ttl_seconds)}

    # ------------------------------------------------------------------ which calls

    def is_careconnect(self, conversation_id: str) -> Optional[bool]:
        """True or False if known, None if the caller should look it up (again)."""
        item = self.client.get_item(TableName=self.table, Key={"pk": {"S": f"CONV#{conversation_id}"}, "sk": {"S": "META"}}).get("Item")
        if item is None:
            return None
        if item["careconnect"]["BOOL"]:
            return True
        # A "no" can be early: transcription can start on the IVR leg, before the
        # flow sets the CareConnect marker. Look again once the "no" is stale.
        recheck_at = int(item.get("recheck_at", {}).get("N", "0"))
        return False if self.clock() < recheck_at else None

    def remember(self, conversation_id: str, careconnect: bool) -> None:
        item = {"pk": {"S": f"CONV#{conversation_id}"}, "sk": {"S": "META"},
                "careconnect": {"BOOL": careconnect}, "expires_at": self._expires()}
        if not careconnect:
            item["recheck_at"] = {"N": str(int(self.clock()) + self.negative_recheck_seconds)}
        self.client.put_item(TableName=self.table, Item=item)

    # ------------------------------------------------------------------ calls

    def start_call(self, conversation_id: str, at: str) -> None:
        self.client.update_item(
            TableName=self.table, Key={"pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": "META"}},
            UpdateExpression="SET started_at = if_not_exists(started_at, :at), expires_at = :exp",
            ExpressionAttributeValues={":at": {"S": at}, ":exp": self._expires()})

    def end_call(self, conversation_id: str, at: str) -> Optional[dict]:
        """Mark the call ended once. Returns the call summary the first time, None on a repeat."""
        try:
            r = self.client.update_item(
                TableName=self.table, Key={"pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": "META"}},
                UpdateExpression="SET ended_at = :at, expires_at = :exp",
                ConditionExpression="attribute_not_exists(ended_at)",
                ExpressionAttributeValues={":at": {"S": at}, ":exp": self._expires()}, ReturnValues="ALL_NEW")
        except self.client.exceptions.ConditionalCheckFailedException:
            return None
        return r["Attributes"]

    # ------------------------------------------------------------------ utterances

    def put_utterance(self, conversation_id: str, offset_ms: int, utterance_id: str, record: dict) -> bool:
        """Store once. Returns False if this utterance is already stored (duplicate delivery)."""
        item = {
            "pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": f"UTT#{offset_ms:010d}#{utterance_id}"},
            "channel": {"S": record["channel"]}, "text": {"S": record["text"]},
            "confidence": _n(record.get("confidence", 0.0)), "truncated": {"BOOL": bool(record.get("truncated"))},
            "entities": {"S": json.dumps(record.get("entities", []), separators=(",", ":"))},
            "published": {"BOOL": False}, "expires_at": self._expires(),
        }
        if record.get("sentiment"):
            item["sentiment"] = {"S": json.dumps(record["sentiment"], separators=(",", ":"))}
        try:
            self.client.put_item(TableName=self.table, Item=item, ConditionExpression="attribute_not_exists(pk)")
            return True
        except self.client.exceptions.ConditionalCheckFailedException:
            return False

    def is_published(self, conversation_id: str, offset_ms: int, utterance_id: str) -> bool:
        item = self.client.get_item(TableName=self.table, ConsistentRead=True,
                                    Key={"pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": f"UTT#{offset_ms:010d}#{utterance_id}"}}).get("Item") or {}
        return bool(item.get("published", {}).get("BOOL"))

    def mark_published(self, conversation_id: str, offset_ms: int, utterance_id: str) -> None:
        self.client.update_item(TableName=self.table,
                                Key={"pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": f"UTT#{offset_ms:010d}#{utterance_id}"}},
                                UpdateExpression="SET published = :t", ExpressionAttributeValues={":t": {"BOOL": True}})

    def add_utterance_to_call(self, conversation_id: str, sentiment: Optional[dict]) -> dict:
        """Count the utterance and add its sentiment scores. Returns the call's running totals."""
        names = {"#u": "utterances"}
        values = {":one": {"N": "1"}, ":exp": self._expires()}
        adds = ["#u :one"]
        if sentiment:
            adds.append("scored :one")
            for k in SENTIMENT_KEYS:
                adds.append(f"s_{k} :{k}")
                values[f":{k}"] = _n(sentiment["scores"].get(k, 0.0))
        r = self.client.update_item(
            TableName=self.table, Key={"pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": "META"}},
            UpdateExpression="ADD " + ", ".join(adds) + " SET expires_at = :exp",
            ExpressionAttributeNames=names, ExpressionAttributeValues=values, ReturnValues="ALL_NEW")
        return r["Attributes"]


def call_sentiment(totals: dict) -> Optional[dict]:
    """The call's average sentiment from the running sums, or None before any patient utterance."""
    scored = int(totals.get("scored", {}).get("N", "0"))
    if not scored:
        return None
    averages = {k: float(totals.get(f"s_{k}", {}).get("N", "0")) / scored for k in SENTIMENT_KEYS}
    label = max(averages, key=averages.get).upper()
    return {"label": label, "score": round(averages[label.lower()], 3), "scored_utterances": scored}
