"""Map one Genesys Cloud conversation (analytics details) to a curated row: minimum fields only.

The curated row is defined in schemas/curated_conversation.schema.json. This
function reads only what's listed below and ignores everything else in the API
response, so message text, free-text summaries, names, phone numbers and the
patient reference can't reach the data lake, even if Genesys Cloud adds fields.
"""

from __future__ import annotations

import re
from typing import Any, Optional

# Customer participant attributes (set by module 01's flows and module 03's handoff),
# and the curated field each one becomes. Nothing else is read from attributes.
ATTRIBUTES = {
    "careconnect.intent": "intent",
    "careconnect.verified": "verified",
    "careconnect.journey_step": "journey_step",
    "careconnect.reason_code": "reason_code",
    "careconnect.handoff_category": "handoff_category",
    "careconnect.handoff_route": "handoff_route",
}
_ID_LIKE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_STEP = re.compile(r"^[a-z0-9_]{1,40}$")
_MEDIA = re.compile(r"^[a-z]{1,20}$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_TIME = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z$")
CUSTOMER_PURPOSES = ("customer", "external")


def _identifier(value: Any, pattern: re.Pattern = _ID_LIKE) -> Optional[str]:
    """A short lowercase identifier, or None. Anything else (free text, odd values) is dropped."""
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if pattern.match(value) else None


def _flag(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def _time(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and _TIME.match(value) else None


def _short(value: Any, limit: int) -> Optional[str]:
    return value[:limit] if isinstance(value, str) and value else None


def curate(raw: dict, ingested_at: str, source: str = "details_jobs") -> Optional[dict]:
    """The curated row for one conversation, or None if it has no usable ID or start time."""
    conversation_id = raw.get("conversationId")
    start = _time(raw.get("conversationStart"))
    if not isinstance(conversation_id, str) or not _UUID.match(conversation_id) or not start:
        return None
    participants = raw.get("participants") or []

    attributes: dict[str, Any] = {}
    channel = None
    for p in participants:
        if p.get("purpose") not in CUSTOMER_PURPOSES:
            continue
        for key, field in ATTRIBUTES.items():
            value = (p.get("attributes") or {}).get(key)
            if value is not None and field not in attributes:
                attributes[field] = value
        if channel is None:
            channel = next((s.get("mediaType") for s in p.get("sessions") or [] if s.get("mediaType")), None)

    metrics = {"nBotInteractions": 0.0, "tFlow": 0.0, "tAcd": 0.0}
    flows = []
    for p in participants:
        for session in p.get("sessions") or []:
            for m in session.get("metrics") or []:
                if m.get("name") in metrics and isinstance(m.get("value"), (int, float)):
                    metrics[m["name"]] += m["value"]
            flow = session.get("flow")
            if isinstance(flow, dict) and flow.get("flowName"):
                flows.append({
                    "name": _short(flow.get("flowName"), 200),
                    "type": _short(flow.get("flowType"), 60),
                    "exit_reason": _short(flow.get("exitReason"), 60),
                    "transfer_type": _short(flow.get("transferType"), 60),
                })

    reached_queue = any(p.get("purpose") == "acd" for p in participants)
    reached_agent = any(p.get("purpose") == "agent" for p in participants)
    return {
        "conversation_id": conversation_id,
        "conversation_start": start,
        "conversation_end": _time(raw.get("conversationEnd")),
        "channel": _identifier(channel, _MEDIA),
        "intent": _identifier(attributes.get("intent")),
        "verified": _flag(attributes.get("verified")),
        "journey_step": _identifier(attributes.get("journey_step"), _STEP),
        "reason_code": _identifier(attributes.get("reason_code")),
        "handoff_category": _identifier(attributes.get("handoff_category")),
        "handoff_route": _identifier(attributes.get("handoff_route")),
        "reached_queue": reached_queue,
        "reached_agent": reached_agent,
        "contained": not reached_queue and not reached_agent,
        "bot_interactions": int(metrics["nBotInteractions"]),
        "flow_seconds": round(metrics["tFlow"] / 1000, 3),
        "queue_seconds": round(metrics["tAcd"] / 1000, 3),
        "flows": flows[:50],
        "source": source,
        "ingested_at": ingested_at,
    }


def object_key(row: dict) -> str:
    """curated/dt=<start date, UTC>/<conversation_id>.json: one key per conversation, so reruns overwrite."""
    return f"curated/dt={row['conversation_start'][:10]}/{row['conversation_id']}.json"
