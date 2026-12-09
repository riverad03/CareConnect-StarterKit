"""When a reminder goes out, and what its schedule is called. Pure functions, no AWS calls.

- Schedule names are derived from the reminder's identity, so a second delivery
  of the same FollowUpPlanned event maps to the same names and EventBridge
  Scheduler rejects the duplicate (ConflictException).
- Reminders are moved forward into the contact-hours window (scenario setting).
- A demo delay replaces the planned time so a demo can show the whole loop.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")


def parse_utc(value: str) -> datetime:
    if not _ISO.match(value):
        raise ValueError("timestamp must be UTC ISO 8601 ending in Z")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def schedule_name(deployment: str, conversation_id: str, participant_id: str, template_id: str) -> str:
    """At most 64 characters (Scheduler limit), stable for the same reminder."""
    digest = hashlib.sha256(f"{conversation_id}:{participant_id}:{template_id}".encode()).hexdigest()[:24]
    return f"cc-{deployment}-{digest}"


def _hhmm(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def within_contact_hours(moment: datetime, contact_hours: Optional[dict]) -> datetime:
    """The first moment at or after `moment` inside the daily window, in the window's time zone."""
    if not contact_hours:
        return moment
    zone = ZoneInfo(contact_hours["timezone"])
    start, end = _hhmm(contact_hours["start"]), _hhmm(contact_hours["end"])
    local = moment.astimezone(zone)
    if start <= local.time() < end:
        return moment
    day = local.date() if local.time() < start else local.date() + timedelta(days=1)
    return datetime.combine(day, start, tzinfo=zone).astimezone(timezone.utc)


def send_time(send_at: str, planned_at: str, now: datetime, contact_hours: Optional[dict] = None,
              demo_delay_minutes: Optional[int] = None) -> datetime:
    """When to send. Never in the past: Scheduler rejects one-time schedules that already passed."""
    if demo_delay_minutes:
        when = parse_utc(planned_at) + timedelta(minutes=int(demo_delay_minutes))
    else:
        when = within_contact_hours(parse_utc(send_at), contact_hours)
    return max(when, now + timedelta(minutes=1))
