"""The subset validator agrees with jsonschema, and schemas stay portable (requirements 1.4, 5.1, 5.4; eval E6)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from careconnect_lib import contracts as validation
from ehr import operations

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"
EXAMPLES = sorted((SCHEMAS / "examples").glob("*.json"))


def schema_for(example: Path) -> tuple[dict, bool]:
    names = [p.name[: -len(".schema.json")] for p in SCHEMAS.glob("*.schema.json")]
    name = max((n for n in names if example.name.startswith(n + ".")), key=len)
    negative = example.name[len(name) + 1:].startswith("invalid.")
    return json.loads((SCHEMAS / f"{name}.schema.json").read_text()), negative


def test_every_operation_has_both_schemas():  # 1.1
    for op in {**operations.READ_OPERATIONS, **operations.WRITE_OPERATIONS}:
        assert (SCHEMAS / f"{op}.input.schema.json").exists(), op
        assert (SCHEMAS / f"{op}.output.schema.json").exists(), op


def test_every_schema_has_valid_and_invalid_examples():  # 1.4
    for schema_path in SCHEMAS.glob("*.schema.json"):
        name = schema_path.name[: -len(".schema.json")]
        labels = [e.name[len(name) + 1:] for e in EXAMPLES if e.name.startswith(name + ".")]
        assert any(not l.startswith("invalid.") for l in labels), name
        assert any(l.startswith("invalid.") for l in labels), name


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda p: p.name)
def test_subset_validator_agrees_with_jsonschema(example):  # 5.4
    schema, negative = schema_for(example)
    payload = json.loads(example.read_text())
    ours = validation.errors(schema, payload)
    reference = list(Draft202012Validator(schema).iter_errors(payload))
    assert bool(ours) == bool(reference) == negative


@pytest.mark.parametrize("schema_path", sorted(SCHEMAS.glob("*.schema.json")), ids=lambda p: p.name)
def test_schemas_use_portable_subset(schema_path):  # 5.1
    schema = json.loads(schema_path.read_text())
    assert validation.unsupported_keywords(schema) == []
    Draft202012Validator.check_schema(schema)
    assert schema["type"] == "object"


# The one deliberate exception: get_followup_contact returns a phone number
# ("address") to module 10 inside AWS, through the follow-up function only.
# It's never a Genesys data action (see test_followup_operations_not_exposed).
ALLOWED_CONTACT_FIELDS = {"get_followup_contact.output.schema.json": {"address"}}


def test_outputs_never_include_identifying_fields():  # 1.3, 5.5
    banned = {"birth_date", "birthDate", "address", "postal_code", "phone", "mrn", "identifier", "family_name", "patient_id"}
    for schema_path in SCHEMAS.glob("*.output.schema.json"):
        allowed = ALLOWED_CONTACT_FIELDS.get(schema_path.name, set())
        text = json.loads(schema_path.read_text())
        found = set()

        def walk(node):
            if isinstance(node, dict):
                found.update(node.get("properties", {}).keys())
                for value in node.get("properties", {}).values():
                    walk(value)
                walk(node.get("items"))

        walk(text)
        assert not found & (banned - allowed), schema_path.name


def test_followup_operations_not_exposed():
    """Grant operations are served only by the follow-up function, never by the Genesys-facing functions."""
    from ehr import operations

    exposed = set(operations.READ_OPERATIONS) | set(operations.WRITE_OPERATIONS)
    assert not exposed & set(operations.FOLLOWUP_OPERATIONS)
    main_tf = (SCHEMAS.parent / "infra" / "main.tf").read_text()
    for op in operations.FOLLOWUP_OPERATIONS:
        assert op not in main_tf, f"{op} must not be listed as a data action operation"


def test_filter_to_schema_drops_nested_extras():
    schema = json.loads((SCHEMAS / "list_active_medications.output.schema.json").read_text())
    value = {"status": "ok", "extra": 1, "medications": [{"medication_id": "m", "display": "d", "reason": "x"}]}
    assert validation.filter_to_schema(schema, value) == {"status": "ok", "medications": [{"medication_id": "m", "display": "d"}]}
