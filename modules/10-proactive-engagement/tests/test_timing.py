"""Schedule names, contact hours and the demo delay."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from conftest import NOW
from reminders import timing


def test_schedule_name_is_stable_and_short():
    a = timing.schedule_name("demo", "c1", "p1", "t1")
    assert a == timing.schedule_name("demo", "c1", "p1", "t1")
    assert a != timing.schedule_name("demo", "c1", "p1", "t2")
    assert a.startswith("cc-demo-") and len(a) <= 64
    assert len(timing.schedule_name("a" * 20, "c", "p", "t")) <= 64


HOURS = {"timezone": "America/New_York", "start": "09:00", "end": "20:00"}


@pytest.mark.parametrize("utc, expected", [
    ("2026-10-31T14:00:00Z", "2026-10-31T14:00:00Z"),   # 10:00 New York: inside
    ("2026-10-31T11:00:00Z", "2026-10-31T13:00:00Z"),   # 07:00: wait for 09:00
    ("2026-11-01T01:30:00Z", "2026-11-01T14:00:00Z"),   # 21:30 EDT on 31 Oct: 09:00 EST next morning (DST ends 1 Nov)
    ("2026-11-02T14:00:00Z", "2026-11-02T14:00:00Z"),   # 09:00 EST: inside
])
def test_contact_hours(utc, expected):
    assert timing.iso(timing.within_contact_hours(timing.parse_utc(utc), HOURS)) == expected


def test_demo_delay_replaces_the_planned_time_and_ignores_hours():
    when = timing.send_time("2026-10-31T14:59:00Z", "2026-10-29T14:59:00Z", NOW, HOURS, demo_delay_minutes=2)
    assert timing.iso(when) == "2026-10-29T15:01:00Z"


def test_never_in_the_past():
    when = timing.send_time("2026-10-01T10:00:00Z", "2026-10-01T09:00:00Z", NOW)
    assert when == NOW.replace(minute=1)


def test_rejects_non_utc_times():
    with pytest.raises(ValueError):
        timing.parse_utc("2026-10-29T15:00:00+01:00")
