"""Normalization, lookup keys and slot generation (requirements 2.4, 2.5, 9.7)."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from conftest import CONFIG
from ehr import matching, slots


@pytest.mark.parametrize("a, b", [("O'Keefe", "okeefe"), ("Renée", "RENEE"), ("Müller-Lüdenscheidt", "muller ludenscheidt")])
def test_name_normalization(a, b):
    assert matching.normalize_name(a) == matching.normalize_name(b)


@pytest.mark.parametrize("value, expected", [("1970-05-06", "1970-05-06"), ("1970-02-30", None), ("05/06/1970", None)])
def test_date_normalization(value, expected):
    assert matching.normalize_date(value) == expected


@pytest.mark.parametrize("value, expected", [("01906", "01906"), ("01906-1234", "01906"), ("123", None)])
def test_postal_normalization(value, expected):
    assert matching.normalize_postal_code(value) == expected


def test_lookup_key_is_ordered_hash():
    values = {"family_name": "testerson", "birth_date": "1970-05-06"}
    key = matching.lookup_key(["family_name", "birth_date"], values)
    assert key.startswith("LOOKUP#") and "testerson" not in key
    assert key == matching.lookup_key(["family_name", "birth_date"], values)
    assert key != matching.lookup_key(["birth_date", "family_name"], values)
    assert matching.lookup_key(["family_name", "birth_date"], {"family_name": "x"}) is None


def test_unknown_factor_in_config_fails_fast():
    with pytest.raises(ValueError, match="ssn"):
        matching.check_factors(["family_name", "ssn"])


APPTS = CONFIG["appointments"]
VISIT = APPTS["services"][0]


def test_dst_change_keeps_local_hours():
    # US DST ends Sunday 1 November 2026. A Monday 09:00 slot is 14:00 UTC after the change (13:00 before).
    now = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
    found = slots.available(APPTS, VISIT, now, booked=set(), limit=None)
    mondays = [s for s in found if s["start_local"].startswith("2026-11-02T09:00")]
    assert mondays[0]["start_utc"] == "2026-11-02T14:00:00Z"
    assert mondays[0]["start_local"].endswith("-05:00")
    thursdays = [s for s in found if s["start_local"].startswith("2026-10-29T09:00")]
    assert thursdays[0]["start_utc"] == "2026-10-29T13:00:00Z"


def test_horizon_and_booked():
    now = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
    all_slots = slots.available(APPTS, VISIT, now, booked=set(), limit=None)
    assert max(s["start_utc"] for s in all_slots) <= "2026-11-10T14:00:00Z"
    first = all_slots[0]["start_utc"]
    remaining = slots.available(APPTS, VISIT, now, booked={first}, limit=None)
    assert first not in {s["start_utc"] for s in remaining}
    assert len(remaining) == len(all_slots) - 1


def test_from_date():
    now = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
    found = slots.available(APPTS, VISIT, now, booked=set(), from_date=date(2026, 11, 4), limit=3)
    assert found[0]["start_local"].startswith("2026-11-04")


def test_slot_id_round_trip():
    assert slots.parse_slot_id(slots.slot_id("visit", "2026-10-29T13:00:00Z")) == ("visit", "2026-10-29T13:00:00Z")
