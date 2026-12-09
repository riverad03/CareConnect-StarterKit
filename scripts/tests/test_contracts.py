"""Tests for scripts/check_contracts.py (eval E6)."""

from __future__ import annotations

import json

import check_contracts
from conftest import valid_manifest

SCHEMA = json.dumps({
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["patient_ref"],
    "properties": {"patient_ref": {"type": "string"}},
    "additionalProperties": False,
})


def build(make_module, files):
    return make_module(manifest=valid_manifest(), files=files)


def test_valid_schema_and_examples_pass(tmp_path, make_module):
    build(make_module, {
        "schemas/verify-output.schema.json": SCHEMA,
        "schemas/examples/verify-output.matched.json": '{"patient_ref": "p-1"}',
        "schemas/examples/verify-output.invalid.extra.json": '{"patient_ref": "p-1", "name": "x"}',
    })
    assert check_contracts.check(tmp_path / "modules") == []


def test_example_that_fails_schema(tmp_path, make_module):
    build(make_module, {
        "schemas/verify-output.schema.json": SCHEMA,
        "schemas/examples/verify-output.bad.json": "{}",
    })
    findings = check_contracts.check(tmp_path / "modules")
    assert any("verify-output.bad.json: (root): required check failed" in f for f in findings), findings


def test_negative_example_that_validates(tmp_path, make_module):
    build(make_module, {
        "schemas/verify-output.schema.json": SCHEMA,
        "schemas/examples/verify-output.ok.json": '{"patient_ref": "p-1"}',
        "schemas/examples/verify-output.invalid.oops.json": '{"patient_ref": "p-2"}',
    })
    findings = check_contracts.check(tmp_path / "modules")
    assert any("negative example unexpectedly validates" in f for f in findings)


def test_invalid_schema(tmp_path, make_module):
    build(make_module, {"schemas/x.schema.json": '{"type": "not-a-type"}'})
    findings = check_contracts.check(tmp_path / "modules")
    assert any("not a valid JSON Schema" in f for f in findings)


def test_schema_without_example(tmp_path, make_module):
    build(make_module, {"schemas/x.schema.json": SCHEMA})
    findings = check_contracts.check(tmp_path / "modules")
    assert any("no valid example" in f for f in findings)


def test_example_without_schema(tmp_path, make_module):
    build(make_module, {"schemas/examples/orphan.ok.json": "{}"})
    findings = check_contracts.check(tmp_path / "modules")
    assert any("no schema named orphan.schema.json" in f for f in findings)


def test_schema_names_with_dots(tmp_path, make_module):
    build(make_module, {
        "schemas/verify_patient.input.schema.json": SCHEMA,
        "schemas/verify_patient.output.schema.json": SCHEMA,
        "schemas/examples/verify_patient.input.ok.json": '{"patient_ref": "p-1"}',
        "schemas/examples/verify_patient.output.ok.json": '{"patient_ref": "p-2"}',
        "schemas/examples/verify_patient.output.invalid.missing.json": "{}",
    })
    assert check_contracts.check(tmp_path / "modules") == []
