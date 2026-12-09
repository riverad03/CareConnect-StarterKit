"""What both functions share: settings, schemas, the readers for modules 06 and 07, the connections table and sending.

Module 09 reads text from module 06's transcript table and module 07's assist
table (declared dependencies) and sends it only over the authenticated
WebSocket. Nothing here logs text, tokens or patient fields.
"""

from __future__ import annotations

import json
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import validate

logs.register_safe_fields("connection_id", "user_id", "message_type", "set_id", "utterance_id", "parts",
                          "recipients", "gone", "detail_type")
logs.set_context(module="09-agent-app")

SENTIMENT_KEYS = ("positive", "negative", "neutral", "mixed")
ENTITY_CATEGORIES = ("MEDICATION", "MEDICAL_CONDITION", "TEST_TREATMENT_PROCEDURE")
MAX_MESSAGE_BYTES = 100_000          # API Gateway WebSocket messages are limited to 128 KB
SUBSCRIPTION_SECONDS = 2 * 3600      # API Gateway closes connections after 2 hours anyway
UNSUBSCRIBED_SECONDS = 60


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_schemas_dir() / f"{name}.schema.json").read_text(encoding="utf-8"))


def settings() -> dict:
    return json.loads(config.get("AGENT_APP_CONFIG"))


# ----------------------------------------------------------------- reading modules 06 and 07

def _sentiment_from_scores(stored: Optional[str]) -> Optional[dict]:
    if not stored:
        return None
    value = json.loads(stored)
    label = value.get("label")
    if label not in ("POSITIVE", "NEGATIVE", "NEUTRAL", "MIXED"):
        return None
    return {"label": label, "score": round(float((value.get("scores") or {}).get(label.lower(), 0.0)), 3)}


def utterance_from_item(item: dict) -> dict:
    """Module 06's UTT# item as the app's utterance (entity category and text only)."""
    _, offset, utterance_id = item["sk"]["S"].split("#", 2)
    entities = [{"category": e["category"], "text": str(e.get("text", ""))[:200]}
                for e in json.loads(item.get("entities", {}).get("S", "[]")) if e.get("category") in ENTITY_CATEGORIES]
    out = {"utterance_id": utterance_id, "offset_ms": int(offset), "channel": item.get("channel", {}).get("S", "unknown"),
           "text": item.get("text", {}).get("S", "")[:4000], "entities": entities[:50]}
    sentiment = _sentiment_from_scores(item.get("sentiment", {}).get("S"))
    if sentiment:
        out["sentiment"] = sentiment
    return out


def call_sentiment_from_meta(item: Optional[dict]) -> Optional[dict]:
    """The call's average patient sentiment from module 06's running sums."""
    if not item:
        return None
    scored = int(item.get("scored", {}).get("N", "0"))
    if not scored:
        return None
    averages = {k: float(item.get(f"s_{k}", {}).get("N", "0")) / scored for k in SENTIMENT_KEYS}
    label = max(averages, key=averages.get)
    return {"label": label.upper(), "score": round(averages[label], 3)}


def suggestion_set_from_item(item: dict) -> dict:
    _, created_ms, set_id = item["sk"]["S"].split("#", 2)
    return {"set_id": set_id, "created_ms": int(created_ms), "red_flag": item.get("red_flag", {}).get("BOOL", False),
            "ai_label": item.get("ai_label", {}).get("S", "")[:200],
            "suggestions": json.loads(item.get("suggestions", {}).get("S", "[]"))}


def summary_from_item(item: dict) -> dict:
    status = item.get("status", {}).get("S", "unavailable")
    sections = json.loads(item["sections"]["S"]) if status == "ready" and "sections" in item else {}
    return {"status": "ready" if status == "ready" else "unavailable",
            "ai_label": item.get("ai_label", {}).get("S", "")[:200], "sections": sections}


class Readers:
    def __init__(self, transcript_table: str, assist_table: str, client: Any):
        self.transcripts = transcript_table
        self.assist = assist_table
        self.client = client

    def _query(self, table: str, conversation_id: str, prefix: Optional[str] = None) -> list[dict]:
        kwargs: dict[str, Any] = {"TableName": table, "ExpressionAttributeValues": {":pk": {"S": f"CALL#{conversation_id}"}}}
        if prefix:
            kwargs["KeyConditionExpression"] = "pk = :pk AND begins_with(sk, :p)"
            kwargs["ExpressionAttributeValues"][":p"] = {"S": prefix}
        else:
            kwargs["KeyConditionExpression"] = "pk = :pk"
        items: list[dict] = []
        while True:
            page = self.client.query(**kwargs)
            items += page.get("Items", [])
            if "LastEvaluatedKey" not in page:
                return items
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def _get(self, table: str, conversation_id: str, sk: str) -> Optional[dict]:
        return self.client.get_item(TableName=table, Key={"pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": sk}}).get("Item")

    def utterance(self, conversation_id: str, offset_ms: int, utterance_id: str) -> Optional[dict]:
        item = self._get(self.transcripts, conversation_id, f"UTT#{offset_ms:010d}#{utterance_id}")
        return utterance_from_item(item) if item else None

    def suggestion_set(self, conversation_id: str, set_id: str) -> Optional[dict]:
        found = [i for i in self._query(self.assist, conversation_id, "SUG#") if i["sk"]["S"].endswith(f"#{set_id}")]
        return suggestion_set_from_item(found[0]) if found else None

    def summary(self, conversation_id: str) -> Optional[dict]:
        item = self._get(self.assist, conversation_id, "SUM")
        if not item or item.get("status", {}).get("S") == "pending":
            return None
        return summary_from_item(item)

    def backlog(self, conversation_id: str) -> dict:
        call = self._query(self.transcripts, conversation_id)
        meta = next((i for i in call if i["sk"]["S"] == "META"), None)
        assist = self._query(self.assist, conversation_id)
        sum_item = next((i for i in assist if i["sk"]["S"] == "SUM" and i.get("status", {}).get("S") != "pending"), None)
        out = {
            "utterances": [utterance_from_item(i) for i in call if i["sk"]["S"].startswith("UTT#")],
            "suggestion_sets": [suggestion_set_from_item(i) for i in assist if i["sk"]["S"].startswith("SUG#")],
            "ended": bool(meta and "ended_at" in meta),
        }
        sentiment = call_sentiment_from_meta(meta)
        if sentiment:
            out["call_sentiment"] = sentiment
        if sum_item:
            out["summary"] = summary_from_item(sum_item)
        return out


def backlog_messages(conversation_id: str, backlog: dict) -> list[dict]:
    """The backlog as one or more messages under the WebSocket size limit. Utterances are split; the rest goes in part 1."""
    first = {k: v for k, v in backlog.items() if k != "utterances"}
    chunks: list[list[dict]] = [[]]
    size = len(json.dumps(first))
    for u in backlog["utterances"]:
        n = len(json.dumps(u)) + 2
        if chunks[-1] and size + n > MAX_MESSAGE_BYTES:
            chunks.append([])
            size = 200
        chunks[-1].append(u)
        size += n
    messages = []
    for i, chunk in enumerate(chunks, start=1):
        m = {"type": "backlog", "conversation_id": conversation_id, "part": i, "parts": len(chunks), "utterances": chunk,
             "suggestion_sets": first["suggestion_sets"] if i == 1 else [], "ended": first["ended"]}
        if i == 1:
            m.update({k: first[k] for k in ("call_sentiment", "summary") if k in first})
        messages.append(m)
    return messages


# ----------------------------------------------------------------- connections

class Connections:
    """pk CONN#<id> / META: user_id, conversation_id, subscribed.  pk SUB#<conversation_id> / CONN#<id>: user_id."""

    def __init__(self, table: str, client: Any, clock: Callable[[], float] = time.time):
        self.table = table
        self.client = client
        self.clock = clock

    def opened(self, connection_id: str) -> None:
        self.client.put_item(TableName=self.table, Item={
            "pk": {"S": f"CONN#{connection_id}"}, "sk": {"S": "META"}, "subscribed": {"BOOL": False},
            "expires_at": {"N": str(int(self.clock()) + UNSUBSCRIBED_SECONDS)}})

    def subscribe(self, connection_id: str, conversation_id: str, user_id: str) -> None:
        expires = {"N": str(int(self.clock()) + SUBSCRIPTION_SECONDS)}
        self.client.put_item(TableName=self.table, Item={
            "pk": {"S": f"CONN#{connection_id}"}, "sk": {"S": "META"}, "subscribed": {"BOOL": True},
            "conversation_id": {"S": conversation_id}, "user_id": {"S": user_id}, "expires_at": expires})
        self.client.put_item(TableName=self.table, Item={
            "pk": {"S": f"SUB#{conversation_id}"}, "sk": {"S": f"CONN#{connection_id}"}, "user_id": {"S": user_id},
            "expires_at": expires})

    def closed(self, connection_id: str) -> None:
        item = self.client.get_item(TableName=self.table, Key={"pk": {"S": f"CONN#{connection_id}"}, "sk": {"S": "META"}}).get("Item")
        if item and "conversation_id" in item:
            self.client.delete_item(TableName=self.table, Key={"pk": {"S": f"SUB#{item['conversation_id']['S']}"},
                                                               "sk": {"S": f"CONN#{connection_id}"}})
        self.client.delete_item(TableName=self.table, Key={"pk": {"S": f"CONN#{connection_id}"}, "sk": {"S": "META"}})

    def subscribers(self, conversation_id: str) -> list[str]:
        now = int(self.clock())
        r = self.client.query(TableName=self.table, KeyConditionExpression="pk = :pk",
                              ExpressionAttributeValues={":pk": {"S": f"SUB#{conversation_id}"}})
        return [i["sk"]["S"].split("#", 1)[1] for i in r.get("Items", []) if int(i.get("expires_at", {}).get("N", "0")) > now]


class Gone(Exception):
    """The connection is closed (API Gateway GoneException)."""


def checked(message: dict) -> bytes:
    """Validate an outgoing message against its schema and encode it."""
    name = "ws_error" if message["type"] == "error" else f"ws_{message['type']}"
    validate(schema(name), message)
    return json.dumps(message, separators=(",", ":")).encode()


def api_sender(endpoint: str) -> Callable[[str, bytes], None]:
    import boto3

    client = boto3.client("apigatewaymanagementapi", endpoint_url=endpoint)

    def send(connection_id: str, data: bytes) -> None:
        try:
            client.post_to_connection(ConnectionId=connection_id, Data=data)
        except client.exceptions.GoneException:
            raise Gone() from None

    return send


def api_closer(endpoint: str) -> Callable[[str], None]:
    import boto3

    client = boto3.client("apigatewaymanagementapi", endpoint_url=endpoint)

    def close(connection_id: str) -> None:
        try:
            client.delete_connection(ConnectionId=connection_id)
        except client.exceptions.GoneException:
            pass

    return close
