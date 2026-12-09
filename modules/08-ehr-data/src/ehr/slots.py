"""Compute bookable appointment slots from a weekly schedule.

Slots are never stored as inventory. Each request computes them from the
schedule in configuration, minus slots that are already booked, so they can't
go stale between demos.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Iterator, Optional
from zoneinfo import ZoneInfo

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def to_utc_string(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime(UTC_FORMAT)


def parse_utc(value: str) -> datetime:
    return datetime.strptime(value, UTC_FORMAT).replace(tzinfo=timezone.utc)


def slot_id(service_id: str, start_utc: str) -> str:
    return f"{service_id}|{start_utc}"


def parse_slot_id(value: str) -> tuple[str, str]:
    service_id, start_utc = value.split("|", 1)
    return service_id, start_utc


def display(moment: datetime) -> str:
    hour = moment.strftime("%I").lstrip("0")
    return f"{moment.strftime('%A, %B')} {moment.day}, {hour}:{moment.strftime('%M %p')}"


def find_service(appointments: dict, service_id: str) -> Optional[dict]:
    return next((s for s in appointments.get("services", []) if s["id"] == service_id), None)


def _ranges(hours: list[str]) -> Iterator[tuple[time, time]]:
    for span in hours:
        start, end = span.split("-")
        yield time.fromisoformat(start), time.fromisoformat(end)


def candidate_starts(appointments: dict, service: dict, now: datetime, from_date: Optional[date] = None) -> Iterator[datetime]:
    """Yield every slot start (timezone-aware, local) inside the notice and horizon windows."""
    tz = ZoneInfo(appointments["timezone"])
    earliest = now + timedelta(hours=appointments.get("min_notice_hours", 0))
    latest = now + timedelta(days=appointments.get("booking_horizon_days", 14))
    step = timedelta(minutes=service["duration_minutes"])

    day = now.astimezone(tz).date()
    if from_date and from_date > day:
        day = from_date
    while day <= latest.astimezone(tz).date():
        for start_t, end_t in _ranges(service.get("hours", {}).get(WEEKDAYS[day.weekday()], [])):
            cursor = datetime.combine(day, start_t, tzinfo=tz)
            end = datetime.combine(day, end_t, tzinfo=tz)
            while cursor + step <= end:
                if earliest <= cursor <= latest:
                    yield cursor
                cursor += step
        day += timedelta(days=1)


def available(appointments: dict, service: dict, now: datetime, booked: set[str],
              from_date: Optional[date] = None, limit: Optional[int] = 10) -> list[dict]:
    slots = []
    for start in candidate_starts(appointments, service, now, from_date):
        start_utc = to_utc_string(start)
        if start_utc in booked:
            continue
        slots.append({
            "slot_id": slot_id(service["id"], start_utc),
            "start_local": start.isoformat(timespec="seconds"),
            "display": display(start),
            "start_utc": start_utc,
        })
        if limit and len(slots) >= limit:
            break
    return slots


def is_offered(appointments: dict, service: dict, now: datetime, start_utc: str) -> bool:
    """True if start_utc is a slot the schedule offers right now (booking is checked separately)."""
    return any(to_utc_string(s) == start_utc for s in candidate_starts(appointments, service, now))
