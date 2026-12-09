#!/usr/bin/env python3
"""Contract check (eval E6): every payload schema is valid and every example matches it.

Layout inside each module:
    schemas/<name>.schema.json                 JSON Schema (draft 2020-12)
    schemas/examples/<name>.<label>.json       must validate against <name>.schema.json
    schemas/examples/<name>.invalid.<label>.json  must NOT validate (negative example)

Every schema needs at least one valid example, so the contract is shown, not just stated.

Usage:
    uv run scripts/check_contracts.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import MODULES_DIR, code_dirs, module_dirs, rel, report  # noqa: E402

SUFFIX = ".schema.json"


def check_module(module: Path) -> list[str]:
    findings: list[str] = []
    schema_dir = module / "schemas"
    if not schema_dir.is_dir():
        return findings

    validators: dict[str, Draft202012Validator] = {}
    for schema_path in sorted(schema_dir.glob(f"*{SUFFIX}")):
        name = schema_path.name[: -len(SUFFIX)]
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            Draft202012Validator.check_schema(schema)
            validators[name] = Draft202012Validator(schema)
        except json.JSONDecodeError as exc:
            findings.append(f"{rel(schema_path)}:{exc.lineno}: not valid JSON")
        except SchemaError as exc:
            findings.append(f"{rel(schema_path)}: not a valid JSON Schema ({exc.message})")

    valid_examples: dict[str, int] = {name: 0 for name in validators}
    examples_dir = schema_dir / "examples"
    for example in sorted(examples_dir.glob("*.json")) if examples_dir.is_dir() else []:
        # Schema names can contain dots (verify_patient.input), so match the
        # longest schema name that prefixes the example's file name.
        matches = [n for n in validators if example.name.startswith(n + ".")]
        if not matches:
            findings.append(f"{rel(example)}: no schema named {example.name.split('.')[0]}{SUFFIX}")
            continue
        name = max(matches, key=len)
        remainder = example.name[len(name) + 1:]
        negative = remainder.startswith("invalid.")
        try:
            payload = json.loads(example.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            findings.append(f"{rel(example)}:{exc.lineno}: not valid JSON")
            continue
        errors = list(validators[name].iter_errors(payload))
        if negative and not errors:
            findings.append(f"{rel(example)}: negative example unexpectedly validates")
        elif not negative and errors:
            first = errors[0]
            path = ".".join(str(p) for p in first.absolute_path) or "(root)"
            findings.append(f"{rel(example)}: {path}: {first.validator} check failed")
        elif not negative:
            valid_examples[name] += 1

    for name, count in valid_examples.items():
        if count == 0:
            findings.append(f"{rel(schema_dir / (name + SUFFIX))}: no valid example in schemas/examples/")
    return findings


def check_copies(modules: list[Path]) -> list[str]:
    """A contract copied into another module (for example module 02's followup_planned, used by
    module 10) must stay identical to every other copy, so the two sides can't drift apart."""
    copies: dict[str, list[Path]] = {}
    for module in modules:
        for schema_path in sorted((module / "schemas").glob(f"*{SUFFIX}")):
            copies.setdefault(schema_path.name, []).append(schema_path)
    findings = []
    for name, paths in sorted(copies.items()):
        first = json.loads(paths[0].read_text(encoding="utf-8"))
        for other in paths[1:]:
            if json.loads(other.read_text(encoding="utf-8")) != first:
                findings.append(f"{rel(other)}: differs from {rel(paths[0])}; copied contracts must match")
    return findings


def check(modules_dir: Path | None = None) -> list[str]:
    # Default: every module and every connector with code (connector.yaml).
    modules = list(module_dirs(modules_dir)) if modules_dir else code_dirs()
    return [f for module in modules for f in check_module(module)] + check_copies(modules)


def main() -> int:
    return report(check(), "Contract problems (E6):")


if __name__ == "__main__":
    sys.exit(main())
