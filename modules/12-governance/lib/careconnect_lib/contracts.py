# GENERATED from shared/python/careconnect_lib/contracts.py by scripts/sync_helpers.py.
# Do not edit this copy. Edit the source in shared/ and re-run the sync.
"""A small JSON Schema validator for the subset CareConnect payload schemas use.

Every payload a module sends or receives has a JSON Schema in the module's
schemas/ folder (eval E6). Modules validate at their boundaries with this
helper: inputs before acting on them, outputs before they leave.

Why not the jsonschema package? The Lambda package is a plain zip of src/,
lib/ and schemas/ with no build step, and the Lambda runtime doesn't include
jsonschema. Keeping to a subset that both JSON Schema and Genesys data action
contracts understand also keeps the contracts portable. The unit tests check
this validator agrees with jsonschema on every example in schemas/examples/.

Error messages name the field path and the rule that failed. They never
include the value, because inputs can contain patient data.
"""

from __future__ import annotations

import re
from typing import Any

SUPPORTED_KEYWORDS = frozenset({
    "title", "description", "type", "properties", "required", "additionalProperties",
    "enum", "pattern", "minLength", "maxLength", "items", "minItems", "maxItems",
})

_TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "null": lambda v: v is None,
}


class InvalidInput(ValueError):
    """Raised when a payload doesn't match its schema. The message is safe to log."""


def errors(schema: dict, value: Any, path: str = "") -> list[str]:
    """Return a list of '<path>: <rule>' strings. Empty means valid."""
    where = path or "(root)"
    found: list[str] = []

    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_TYPE_CHECKS[t](value) for t in types):
            return [f"{where}: type"]

    if "enum" in schema and value not in schema["enum"]:
        found.append(f"{where}: enum")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            found.append(f"{where}: minLength")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            found.append(f"{where}: maxLength")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            found.append(f"{where}: pattern")

    if isinstance(value, dict):
        props = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                found.append(f"{path + '.' if path else ''}{name}: required")
        for name, item in value.items():
            child = f"{path}.{name}" if path else name
            if name in props:
                found.extend(errors(props[name], item, child))
            elif schema.get("additionalProperties") is False:
                found.append(f"{child}: additionalProperties")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            found.append(f"{where}: minItems")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            found.append(f"{where}: maxItems")
        if "items" in schema:
            for index, item in enumerate(value):
                found.extend(errors(schema["items"], item, f"{path}[{index}]"))

    return found


def validate(schema: dict, value: Any) -> None:
    problems = errors(schema, value)
    if problems:
        raise InvalidInput("; ".join(problems))


def unsupported_keywords(schema: Any, path: str = "") -> list[str]:
    """Keywords outside the portable subset (used by tests to keep contracts portable)."""
    found: list[str] = []
    if isinstance(schema, dict):
        for key, sub in schema.items():
            if key not in SUPPORTED_KEYWORDS:
                found.append(f"{path or '(root)'}: {key}")
            if key == "properties":
                for name, prop in sub.items():
                    found.extend(unsupported_keywords(prop, f"{path}.{name}" if path else name))
            elif key == "items":
                found.extend(unsupported_keywords(sub, f"{path}[]"))
    return found


def filter_to_schema(schema: dict, value: Any) -> Any:
    """Drop any field the schema doesn't declare, so a bug can't leak extra data."""
    if isinstance(value, dict) and "properties" in schema:
        props = schema["properties"]
        return {k: filter_to_schema(props[k], v) for k, v in value.items() if k in props}
    if isinstance(value, list) and "items" in schema:
        return [filter_to_schema(schema["items"], v) for v in value]
    return value
