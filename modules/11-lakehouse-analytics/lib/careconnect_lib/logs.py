# GENERATED from shared/python/careconnect_lib/logs.py by scripts/sync_helpers.py.
# Do not edit this copy. Edit the source in shared/ and re-run the sync.
"""Structured JSON logging that can't leak patient data by accident.

CareConnect logs IDs and outcomes, never patient fields or transcript text
(eval E14). This helper enforces that with an allowlist:

- Only field names in SAFE_FIELDS (plus any a module registers) are written.
  Anything else is dropped, and the record says how many fields were dropped.
- Values must be simple types (str, int, float, bool, None). Strings are
  truncated so a stray payload can't end up in a log line.
- Exceptions are logged by type only. Exception messages often contain the
  data that caused them, so they're never written.

Example:
    from careconnect_lib import logs

    logs.info("patient_verified", outcome="matched", conversation_id=cid, patient_ref=ref)
    try:
        ...
    except Exception as exc:
        logs.exception("ehr_lookup_failed", exc, conversation_id=cid)

Lambda sends stdout to CloudWatch Logs, so records are printed as one JSON
object per line.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any

# Field names that are safe to log. Keep these to identifiers, outcomes and
# measurements. "patient_ref" is an opaque record ID, never a name or MRN.
SAFE_FIELDS = frozenset({
    "event",
    "level",
    "timestamp",
    "module",
    "deployment",
    "request_id",
    "conversation_id",
    "interaction_id",
    "patient_ref",
    "outcome",
    "status",
    "reason_code",
    "error_code",
    "error_type",
    "intent_id",
    "route",
    "adapter_path",
    "backend",
    "step",
    "attempt",
    "count",
    "duration_ms",
    "dropped_fields",
})

MAX_STRING_LENGTH = 128

_extra_safe_fields: set[str] = set()
_context: dict[str, Any] = {}


def register_safe_fields(*names: str) -> None:
    """Allow more field names for this module. Only add identifiers or outcomes, never patient data."""
    _extra_safe_fields.update(names)


def set_context(**fields: Any) -> None:
    """Fields added to every record, for example module and deployment names."""
    _context.update(fields)


def clear_context() -> None:
    _context.clear()


def _safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value if len(value) <= MAX_STRING_LENGTH else value[:MAX_STRING_LENGTH] + "…"
    # Lists, dicts and objects can carry payloads; log only their type.
    return f"<{type(value).__name__}>"


def build_record(event: str, level: str, fields: dict[str, Any]) -> dict[str, Any]:
    allowed = SAFE_FIELDS | _extra_safe_fields
    merged = {**_context, **fields}
    record: dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "level": level,
        "event": _safe_value(event),
    }
    dropped = 0
    for name, value in merged.items():
        if name in allowed and name not in ("timestamp", "level", "event"):
            record[name] = _safe_value(value)
        elif name not in allowed:
            dropped += 1
    if dropped:
        record["dropped_fields"] = dropped
    return record


def _emit(record: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n")
    sys.stdout.flush()


def info(event: str, **fields: Any) -> None:
    _emit(build_record(event, "INFO", fields))


def warning(event: str, **fields: Any) -> None:
    _emit(build_record(event, "WARNING", fields))


def error(event: str, **fields: Any) -> None:
    _emit(build_record(event, "ERROR", fields))


def exception(event: str, exc: BaseException, **fields: Any) -> None:
    """Log an exception by type only. The message is never written."""
    _emit(build_record(event, "ERROR", {**fields, "error_type": type(exc).__name__}))
