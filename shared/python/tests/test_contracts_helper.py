"""Tests for shared/python/careconnect_lib/contracts.py: the portable validator agrees with jsonschema."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

# Load the shared source by path (another module's vendored careconnect_lib may already be imported).
_SOURCE = Path(__file__).resolve().parent.parent / "careconnect_lib" / "contracts.py"
_spec = importlib.util.spec_from_file_location("shared_careconnect_contracts", _SOURCE)
contracts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contracts)

REPO = Path(__file__).resolve().parents[3]


def all_examples():
    """Every example in every module's schemas/examples/, paired with its schema."""
    for schema_dir in sorted(REPO.glob("modules/*/schemas")):
        names = [p.name[: -len(".schema.json")] for p in schema_dir.glob("*.schema.json")]
        for example in sorted((schema_dir / "examples").glob("*.json")):
            matches = [n for n in names if example.name.startswith(n + ".")]
            if matches:
                name = max(matches, key=len)
                yield pytest.param(schema_dir / f"{name}.schema.json", example,
                                   example.name[len(name) + 1:].startswith("invalid."),
                                   id=f"{schema_dir.parent.name}/{example.name}")


@pytest.mark.parametrize("schema_path, example, negative", list(all_examples()))
def test_agrees_with_jsonschema_on_every_module_example(schema_path, example, negative):
    schema = json.loads(schema_path.read_text())
    payload = json.loads(example.read_text())
    ours = contracts.errors(schema, payload)
    reference = list(Draft202012Validator(schema).iter_errors(payload))
    assert bool(ours) == bool(reference) == negative


def test_every_module_schema_uses_the_portable_subset():
    for schema_path in REPO.glob("modules/*/schemas/*.schema.json"):
        assert contracts.unsupported_keywords(json.loads(schema_path.read_text())) == [], schema_path.name


def test_messages_name_path_and_rule_never_value():
    schema = {"type": "object", "properties": {"dob": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}},
              "required": ["dob", "name"], "additionalProperties": False}
    with pytest.raises(contracts.InvalidInput) as info:
        contracts.validate(schema, {"dob": "March 5 1970", "extra": "Alex Testerson"})
    message = str(info.value)
    assert "dob: pattern" in message and "name: required" in message and "extra: additionalProperties" in message
    assert "March" not in message and "Alex" not in message


def test_filter_to_schema_drops_undeclared_fields_at_every_level():
    schema = {"type": "object", "properties": {"a": {"type": "string"},
              "items": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}}}}}}
    value = {"a": "x", "secret": 1, "items": [{"id": "1", "dob": "y"}]}
    assert contracts.filter_to_schema(schema, value) == {"a": "x", "items": [{"id": "1"}]}
