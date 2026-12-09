"""Normalize verification factors and build lookup keys.

A caller says "o'keefe", the record says "O'Keefe". Normalizing both sides the
same way makes verification forgiving about formatting without loosening the
match itself.

Lookup keys are SHA-256 hashes of the normalized values, so raw names and
dates of birth never appear in DynamoDB keys, metrics or error messages.
This is not anonymization (dates of birth are guessable); it keeps PHI out of
places it doesn't need to be. Demo-only, with synthetic data.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date
from typing import Callable, Optional


def normalize_name(value: str) -> Optional[str]:
    decomposed = unicodedata.normalize("NFKD", value)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^0-9a-z]", "", without_marks.casefold())
    return cleaned or None


def normalize_date(value: str) -> Optional[str]:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value or ""):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def normalize_postal_code(value: str) -> Optional[str]:
    digits = re.sub(r"\D", "", value or "")
    return digits[:5] if len(digits) >= 5 else None


def normalize_phone(value: str) -> Optional[str]:
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) >= 7 else None


def _first(items, default=None):
    return items[0] if items else default


def _official_name(patient: dict) -> dict:
    names = patient.get("name") or []
    return next((n for n in names if n.get("use") == "official"), _first(names, {}))


# factor name -> (normalizer, how to read it from a FHIR Patient)
FACTORS: dict[str, tuple[Callable[[str], Optional[str]], Callable[[dict], Optional[str]]]] = {
    "family_name": (normalize_name, lambda p: _official_name(p).get("family")),
    "given_name": (normalize_name, lambda p: _first(_official_name(p).get("given") or [])),
    "birth_date": (normalize_date, lambda p: p.get("birthDate")),
    "postal_code": (normalize_postal_code, lambda p: _first(p.get("address") or [], {}).get("postalCode")),
    "phone": (normalize_phone, lambda p: _first(
        [t.get("value") for t in p.get("telecom") or [] if t.get("system") == "phone"])),
}


def check_factors(names: list[str]) -> None:
    unknown = [n for n in names if n not in FACTORS]
    if unknown:
        raise ValueError(f"unknown verification factors in configuration: {', '.join(unknown)}")


def normalize(factor: str, value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    return FACTORS[factor][0](str(value))


def from_patient(factor: str, patient: dict) -> Optional[str]:
    return normalize(factor, FACTORS[factor][1](patient))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def lookup_key(primary_factors: list[str], values: dict[str, Optional[str]]) -> Optional[str]:
    """Key for the primary factors, in configured order. None if any value is missing or invalid."""
    parts = []
    for factor in primary_factors:
        normalized = values.get(factor)
        if normalized is None:
            return None
        parts.append(f"{factor}={normalized}")
    return "LOOKUP#" + _digest("|".join(parts))


def factor_hash(factor: str, normalized: str) -> str:
    return _digest(f"{factor}={normalized}")
