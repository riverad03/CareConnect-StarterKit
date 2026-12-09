"""What both functions share: settings, the scenario content, the transcript reader, the assist table and publishing.

Module 07 reads the call from module 06's transcript table (a declared
dependency) and writes its own results to the assist table. Neither function
logs transcript, suggestion or summary text.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import validate

logs.register_safe_fields("utterance_id", "set_id", "guardrail", "record_id", "red_flag", "passage_count",
                          "suggestion_count", "source_doc_ids", "sections", "truncated", "utterances", "purpose",
                          "retrieve_ms", "model_ms")
logs.set_context(module="07-agent-assist")

SOURCE = "careconnect.assist"
CHANNEL_LABELS = {"patient": "Patient", "nurse": "Nurse"}


# ----------------------------------------------------------------- packaged files

def _package_root() -> Path:
    here = Path(__file__).resolve()
    for candidate in (here.parent.parent, here.parent.parent.parent):
        if (candidate / "schemas").is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_package_root() / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Scenario:
    """Story content from the scenario pack, written into the package by Terraform (scenario.json)."""
    suggest_system: str
    summary_system: str
    summary_sections: list[dict]                  # [{"key", "label"}]
    red_flags: list[str]
    red_flag_escalation: dict                     # {"text", "doc_id"}
    documents: dict[str, dict] = field(default_factory=dict)   # doc_id -> {"title", "body"}

    @classmethod
    def from_dict(cls, data: dict) -> "Scenario":
        return cls(suggest_system=data["suggest_system_prompt"], summary_system=data["summary_system_prompt"],
                   summary_sections=list(data["summary_sections"]), red_flags=list(data["red_flags"]),
                   red_flag_escalation=dict(data["red_flag_escalation"]),
                   documents={d["doc_id"]: {"title": d["title"], "body": d["body"]} for d in data.get("kb_documents", [])})


@lru_cache(maxsize=1)
def packaged_scenario() -> Scenario:
    return Scenario.from_dict(json.loads((_package_root() / "scenario.json").read_text(encoding="utf-8")))


def settings() -> dict:
    return json.loads(config.get("ASSIST_CONFIG"))


# ----------------------------------------------------------------- time

def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ----------------------------------------------------------------- module 06's transcript (read only)

@dataclass(frozen=True)
class Utterance:
    utterance_id: str
    offset_ms: int
    channel: str            # patient | nurse | unknown
    text: str
    entities: tuple = ()    # ({"category", "text", ...}, ...)


def _clean(text: str) -> str:
    """Transcript text goes inside a tagged block in the prompt. Angle brackets are removed so speech can't close the block."""
    return re.sub(r"[<>]", " ", text).strip()


class TranscriptReader:
    def __init__(self, table: str, client: Any):
        self.table = table
        self.client = client

    def _query(self, conversation_id: str, newest_first: bool, limit: Optional[int]) -> list[Utterance]:
        kwargs: dict[str, Any] = {
            "TableName": self.table, "ScanIndexForward": not newest_first,
            "KeyConditionExpression": "pk = :pk AND begins_with(sk, :utt)",
            "ExpressionAttributeValues": {":pk": {"S": f"CALL#{conversation_id}"}, ":utt": {"S": "UTT#"}},
        }
        if limit:
            kwargs["Limit"] = limit
        found: list[Utterance] = []
        while True:
            page = self.client.query(**kwargs)
            for item in page.get("Items", []):
                _, offset, utterance_id = item["sk"]["S"].split("#", 2)
                found.append(Utterance(utterance_id=utterance_id, offset_ms=int(offset), channel=item.get("channel", {}).get("S", "unknown"),
                                       text=_clean(item.get("text", {}).get("S", "")),
                                       entities=tuple(json.loads(item.get("entities", {}).get("S", "[]")))))
            if limit or "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return found

    def recent(self, conversation_id: str, limit: int = 6) -> list[Utterance]:
        """The call's latest utterances, oldest first."""
        return list(reversed(self._query(conversation_id, newest_first=True, limit=limit)))

    def whole_call(self, conversation_id: str) -> list[Utterance]:
        return self._query(conversation_id, newest_first=False, limit=None)


def transcript_lines(utterances: list[Utterance]) -> list[str]:
    return [f"{CHANNEL_LABELS.get(u.channel, 'Speaker')}: {u.text}" for u in utterances if u.text]


def request_lines(context: str, prompt: str) -> list[str]:
    """An E10/E9 request as transcript lines: the context's lines, then the prompt as the patient's latest line."""
    lines = [_clean(line) for line in (context or "").splitlines() if line.strip()]
    return lines + [f"Patient: {_clean(prompt)}"]


# ----------------------------------------------------------------- module 07's assist table

class AssistStore:
    def __init__(self, table: str, client: Any, ttl_hours: int = 24, clock: Callable[[], float] = time.time):
        self.table = table
        self.client = client
        self.ttl_seconds = ttl_hours * 3600
        self.clock = clock

    def _expires(self) -> dict:
        return {"N": str(int(self.clock()) + self.ttl_seconds)}

    def claim_suggestion_slot(self, conversation_id: str, window_ms: int) -> bool:
        """At most one suggestion per call per window. False if another one ran inside the window."""
        now = int(self.clock() * 1000)
        try:
            self.client.update_item(
                TableName=self.table, Key={"pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": "ASSIST"}},
                UpdateExpression="SET last_suggested_at = :now, expires_at = :exp",
                ConditionExpression="attribute_not_exists(last_suggested_at) OR last_suggested_at <= :cutoff",
                ExpressionAttributeValues={":now": {"N": str(now)}, ":cutoff": {"N": str(now - window_ms)}, ":exp": self._expires()})
            return True
        except self.client.exceptions.ConditionalCheckFailedException:
            return False

    def put_suggestions(self, conversation_id: str, set_id: str, record: dict) -> None:
        item = {
            "pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": f"SUG#{int(self.clock() * 1000):013d}#{set_id}"},
            "suggestions": {"S": json.dumps(record["suggestions"], separators=(",", ":"))},
            "utterance_id": {"S": record["utterance_id"]}, "red_flag": {"BOOL": record["red_flag"]},
            "guardrail": {"S": record["guardrail"]}, "ai_label": {"S": record["ai_label"]},
            "expires_at": self._expires(),
        }
        if record.get("record_id"):
            item["record_id"] = {"S": record["record_id"]}
        self.client.put_item(TableName=self.table, Item=item)

    def claim_summary(self, conversation_id: str) -> bool:
        try:
            self.client.put_item(TableName=self.table, ConditionExpression="attribute_not_exists(pk)", Item={
                "pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": "SUM"}, "status": {"S": "pending"}, "expires_at": self._expires()})
            return True
        except self.client.exceptions.ConditionalCheckFailedException:
            return False

    def release_summary(self, conversation_id: str) -> None:
        """Undo a claim after a failure, so the queue's retry can summarize the call."""
        self.client.delete_item(TableName=self.table, Key={"pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": "SUM"}},
                                ConditionExpression="#s = :pending", ExpressionAttributeNames={"#s": "status"},
                                ExpressionAttributeValues={":pending": {"S": "pending"}})

    def finish_summary(self, conversation_id: str, record: dict) -> None:
        item = {
            "pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": "SUM"}, "status": {"S": record["status"]},
            "guardrail": {"S": record["guardrail"]}, "truncated": {"BOOL": record["truncated"]},
            "ai_label": {"S": record["ai_label"]}, "expires_at": self._expires(),
        }
        if record.get("sections") is not None:
            item["sections"] = {"S": json.dumps(record["sections"], separators=(",", ":"))}
        if record.get("record_id"):
            item["record_id"] = {"S": record["record_id"]}
        self.client.put_item(TableName=self.table, Item=item)


# ----------------------------------------------------------------- publishing

def publish(put_events: Callable[[list[dict]], dict], bus: str, detail_type: str, schema_name: str, detail: dict) -> None:
    validate(schema(schema_name), detail)   # the contract: IDs and counts only leave this module
    r = put_events([{"Source": SOURCE, "DetailType": detail_type, "EventBusName": bus, "Detail": json.dumps(detail)}])
    if r.get("FailedEntryCount"):
        raise RuntimeError(f"PutEvents rejected {detail_type}")


def new_id() -> str:
    return uuid.uuid4().hex


def parse_json_object(text: str) -> Optional[dict]:
    """The model's answer as a JSON object, tolerating text around it. None if there isn't one."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
