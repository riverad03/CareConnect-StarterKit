"""Ingest entry point: fetch a window of conversations, keep the minimum fields, write one row per conversation.

Invoked by EventBridge Scheduler (hourly by default) with any event: the window
is the last LOOKBACK_HOURS. The source decides which Genesys Cloud API serves
which part of the window (see sources.py). Invoke it directly with {"start": ..., "end": ...}
(ISO 8601, UTC) to ingest a given window, for example for the step 8 test or a backfill.

Rows go to s3://<LAKE_BUCKET>/curated/dt=<day>/<conversation_id>.json, encrypted
with the module's key. The same conversation always gets the same key, so
overlapping runs overwrite instead of duplicating. Raw API responses are never
written anywhere. Logs hold counts and the window only.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, filter_to_schema, validate

from .mapping import curate, object_key
from .sources import make_source

logs.register_safe_fields("source", "written", "skipped", "invalid", "window_start", "window_end",
                          "from_jobs", "from_query")
logs.set_context(module="11-lakehouse-analytics")


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=1)
def row_schema() -> dict:
    return json.loads((_schemas_dir() / "curated_conversation.schema.json").read_text(encoding="utf-8"))


def _parse(value: Any, name: str) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise InvalidInput(f"{name}: not an ISO 8601 time") from None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def window(event: Any, now: datetime, lookback_hours: int) -> tuple[datetime, datetime]:
    """The window to fetch: the event's {start, end}, else the last lookback_hours."""
    if isinstance(event, dict) and event.get("start") and event.get("end"):
        start, end = _parse(event["start"], "start"), _parse(event["end"], "end")
        if not start < end <= now + timedelta(minutes=5):
            raise InvalidInput("window: start must be before end, and end not in the future")
        return start, end
    return now - timedelta(hours=lookback_hours), now


def ingest(conversations: Iterable[dict], put: Callable[[str, bytes], None], ingested_at: str,
           source: str) -> dict[str, int]:
    """Curate, validate and write each conversation. Returns counts."""
    counts = {"written": 0, "skipped": 0, "invalid": 0}
    schema = row_schema()
    for raw in conversations:
        row = curate(raw, ingested_at, source)
        if row is None:
            counts["skipped"] += 1
            continue
        row = filter_to_schema(schema, row)
        try:
            validate(schema, row)
        except InvalidInput:
            counts["invalid"] += 1
            continue
        put(object_key(row), json.dumps(row, separators=(",", ":"), sort_keys=True).encode())
        counts["written"] += 1
    return counts


def _s3_put() -> Callable[[str, bytes], None]:
    import boto3

    s3 = boto3.client("s3")
    bucket, key_arn = config.get("LAKE_BUCKET"), config.get("LAKE_KMS_KEY_ARN")

    def put(key: str, body: bytes) -> None:
        s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType="application/json",
                      ServerSideEncryption="aws:kms", SSEKMSKeyId=key_arn)

    return put


def _genesys():
    from careconnect_lib.genesys import GenesysClient

    return GenesysClient(config.get("GENESYS_REGION"), config.get("GENESYS_SECRET_ARN"))


def handle(event: Any, now: Optional[datetime] = None, client: Any = None,
           put: Optional[Callable[[str, bytes], None]] = None) -> dict:
    started = time.monotonic()
    now = now or datetime.now(timezone.utc)
    source_name = config.get("INSIGHTS_SOURCE", "details_jobs")
    start, end = window(event, now, config.get_int("LOOKBACK_HOURS", 3))
    fields = {"source": source_name, "window_start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
              "window_end": end.strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        source = make_source(source_name, client or _genesys())
        counts = ingest(source.conversations(start, end), put or _s3_put(), now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        source_name)
        counts.update(getattr(source, "counts", {}))  # how many came from each API (details_jobs: jobs, query)
    except Exception as exc:
        logs.exception("insights_ingest_failed", exc, duration_ms=round((time.monotonic() - started) * 1000), **fields)
        raise
    logs.info("insights_ingest", outcome="ok", duration_ms=round((time.monotonic() - started) * 1000), **fields, **counts)
    return {**fields, **counts}


def handler(event: Any, context: Any = None) -> dict:
    return handle(event)
