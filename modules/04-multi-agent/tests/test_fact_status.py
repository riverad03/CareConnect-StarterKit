"""fact_status contract (spec 04-evidence-investigation, task 1.2).
Checks the examples with the portable validator the code uses at runtime, and that the
schema stays inside the portable keyword subset. Self-contained (E2).
"""
from __future__ import annotations
import json
from pathlib import Path
import pytest
from careconnect_lib.contracts import InvalidInput, unsupported_keywords, validate
SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"
SCHEMA = json.loads((SCHEMAS / "fact_status.schema.json").read_text(encoding="utf-8"))
def examples(prefix: str) -> list[Path]:
    return sorted((SCHEMAS / "examples").glob(f"fact_status.{prefix}*.json"))
def test_schema_uses_only_portable_keywords() -> None:
    assert unsupported_keywords(SCHEMA) == []
@pytest.mark.parametrize("path", [p for p in examples("") if ".invalid." not in p.name], ids=lambda p: p.name)
def test_valid_examples_validate(path: Path) -> None:
    validate(SCHEMA, json.loads(path.read_text(encoding="utf-8")))
@pytest.mark.parametrize("path", examples("invalid."), ids=lambda p: p.name)
def test_invalid_examples_are_refused(path: Path) -> None:
    with pytest.raises(InvalidInput):
        validate(SCHEMA, json.loads(path.read_text(encoding="utf-8")))
def test_unknown_is_not_a_boolean() -> None:
    # The whole point of the schema: a boolean can never stand in for unknown.
    for value in (True, False, None):
        with pytest.raises(InvalidInput):
            validate(SCHEMA, {"criterion_id": "knee_osteoarthritis", "status": value, "source": "none", "as_of": None})
