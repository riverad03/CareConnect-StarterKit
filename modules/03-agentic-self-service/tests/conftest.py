"""Shared fixtures for module 03 tests. Self-contained: synthetic requests and a fake Genesys Cloud. No network."""

from __future__ import annotations

import pytest

from handoff import handler

CONV = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
REF = "pr_" + "A" * 32
CATEGORIES = ["help_a", "help_b", "patient_asked", "red_flag"]
ROUTES = {"red_flag": "queue_urgent", "default": "queue_general"}
KEY = "-".join(["synthetic", "test", "shared", "value"])   # built from parts: never a real credential


def request(category="patient_asked", summary="Wants to talk to someone about a prescription.", **extra):
    return {"conversation_id": CONV, "patient_ref": REF, "category": category, "summary": summary, **extra}


class FakeGenesys:
    def __init__(self):
        self.writes: list[tuple[str, dict]] = []

    def __call__(self, conversation_id, attributes):
        self.writes.append((conversation_id, attributes))


@pytest.fixture
def genesys():
    return FakeGenesys()


@pytest.fixture
def rt(genesys):
    return handler.Runtime(categories=CATEGORIES, routes=ROUTES, set_attributes=genesys)
