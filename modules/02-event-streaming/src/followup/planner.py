"""Decide what a wrap-up should produce. Pure functions: no AWS, no Genesys.

Input: the trimmed after-call-work event and the module configuration built by
Terraform from the scenario pack (FOLLOWUP_CONFIG). Output: a Plan with the
tasks to create and the reminders to hand off, or None when the wrap-up code
isn't one the scenario knows.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

# Genesys workitems must be due within 365 days of creation.
MAX_DUE_HOURS = 365 * 24


@dataclass(frozen=True)
class PlannedTask:
    task_id: str
    title: str
    date_due: str      # ISO 8601 UTC, "Z"
    external_tag: str  # idempotency tag stored on the workitem


@dataclass(frozen=True)
class PlannedReminder:
    template_id: str
    send_at: str


@dataclass(frozen=True)
class Plan:
    wrapup_key: str
    tasks: list[PlannedTask] = field(default_factory=list)
    reminders: list[PlannedReminder] = field(default_factory=list)


def from_epoch_ms(value: int) -> datetime:
    """Genesys detail events carry eventTime as milliseconds since the Unix epoch."""
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def external_tag(conversation_id: str, participant_id: str, task_id: str) -> str:
    digest = hashlib.sha256(f"{conversation_id}:{participant_id}:{task_id}".encode()).hexdigest()
    return "cc-" + digest[:32]


def plan(event: dict, config: dict) -> Optional[Plan]:
    """Return the plan for this wrap-up, or None for a code the scenario doesn't list."""
    entry = config["wrapup_codes"].get(event["wrapup_code_id"])
    if entry is None:
        return None
    wrapped_up = from_epoch_ms(event["event_time_ms"])
    tasks = [
        PlannedTask(
            task_id=t["id"],
            title=t["title"],
            date_due=iso(wrapped_up + timedelta(hours=min(float(t["due_in_hours"]), MAX_DUE_HOURS))),
            external_tag=external_tag(event["conversation_id"], event["participant_id"], t["id"]),
        )
        for t in entry.get("tasks", [])
    ]
    reminders = [
        PlannedReminder(template_id=r["template"],
                        send_at=iso(wrapped_up + timedelta(hours=float(r["send_after_hours"]))))
        for r in entry.get("reminders", [])
    ]
    return Plan(wrapup_key=entry["key"], tasks=tasks, reminders=reminders)


def workitem_description(conversation_id: str, intent: str, verified: bool) -> str:
    """Neutral wording; the story lives in the task title from the scenario pack."""
    return (f"Follow-up for conversation {conversation_id}. Intent: {intent}. "
            f"Patient verified: {'yes' if verified else 'no'}. Created by CareConnect step 7.")
