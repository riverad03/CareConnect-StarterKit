"""Module 03 carries its own copy of module 01's web messaging guest client (every module stands alone).

The two copies must stay byte-for-byte equal: change module 01's, then copy it over.
"""
from __future__ import annotations

from pathlib import Path

MODULES = Path(__file__).resolve().parents[2] / "modules"
SOURCE = MODULES / "01-front-door" / "src" / "frontdoor_tools" / "guest.py"
COPIES = [MODULES / "03-agentic-self-service" / "src" / "handoff" / "guest.py"]


def test_guest_copies_match_module_01():
    original = SOURCE.read_bytes()
    for copy in COPIES:
        assert copy.read_bytes() == original, f"{copy.relative_to(MODULES)} differs from {SOURCE.relative_to(MODULES)}: copy it over"
