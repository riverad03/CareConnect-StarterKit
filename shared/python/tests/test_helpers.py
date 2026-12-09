"""Tests for the shared helpers in shared/python/careconnect_lib/."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from careconnect_lib import config, logs  # noqa: E402


# ------------------------------------------------------------------ config

def test_get_returns_value(monkeypatch):
    monkeypatch.setenv("CC_TABLE", "t1")
    assert config.get("CC_TABLE") == "t1"


def test_get_missing_names_the_variable(monkeypatch):
    monkeypatch.delenv("CC_TABLE", raising=False)
    with pytest.raises(config.MissingSetting, match="CC_TABLE"):
        config.get("CC_TABLE")


def test_get_default(monkeypatch):
    monkeypatch.delenv("CC_TABLE", raising=False)
    assert config.get("CC_TABLE", "fallback") == "fallback"


@pytest.mark.parametrize("raw, expected", [("true", True), ("0", False), ("Yes", True), ("off", False)])
def test_get_bool(monkeypatch, raw, expected):
    monkeypatch.setenv("CC_FLAG", raw)
    assert config.get_bool("CC_FLAG") is expected


def test_get_bool_rejects_other_values(monkeypatch):
    monkeypatch.setenv("CC_FLAG", "maybe")
    with pytest.raises(config.MissingSetting):
        config.get_bool("CC_FLAG")


def test_get_int(monkeypatch):
    monkeypatch.setenv("CC_N", "42")
    assert config.get_int("CC_N") == 42
    monkeypatch.setenv("CC_N", "x")
    with pytest.raises(config.MissingSetting):
        config.get_int("CC_N")


def test_require_reports_all_missing(monkeypatch):
    monkeypatch.setenv("CC_A", "a")
    monkeypatch.delenv("CC_B", raising=False)
    monkeypatch.delenv("CC_C", raising=False)
    with pytest.raises(config.MissingSetting, match="CC_B, CC_C"):
        config.require("CC_A", "CC_B", "CC_C")


# ------------------------------------------------------------------ logs

@pytest.fixture(autouse=True)
def _reset_logs():
    logs.clear_context()
    logs._extra_safe_fields.clear()
    yield
    logs.clear_context()
    logs._extra_safe_fields.clear()


def read_record(capsys) -> dict:
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1
    return json.loads(out[0])


def test_safe_fields_are_written(capsys):
    logs.info("patient_verified", outcome="matched", conversation_id="c-1", patient_ref="p-1")
    record = read_record(capsys)
    assert record["event"] == "patient_verified"
    assert record["outcome"] == "matched"
    assert record["patient_ref"] == "p-1"
    assert record["level"] == "INFO"


def test_unknown_fields_are_dropped(capsys):
    logs.info("lookup", patient_name="Synthetic Person", birth_date="1980-01-01", outcome="ok")
    record = read_record(capsys)
    assert "patient_name" not in record
    assert "birth_date" not in record
    assert record["dropped_fields"] == 2
    assert "Synthetic Person" not in json.dumps(record)


def test_exception_message_never_written(capsys):
    try:
        raise ValueError("record for Synthetic Person, DOB 1980-01-01")
    except ValueError as exc:
        logs.exception("lookup_failed", exc, conversation_id="c-1")
    record = read_record(capsys)
    assert record["error_type"] == "ValueError"
    assert "Synthetic" not in json.dumps(record)
    assert record["level"] == "ERROR"


def test_complex_values_logged_by_type_only(capsys):
    logs.info("payload", outcome={"name": "Synthetic Person"})
    record = read_record(capsys)
    assert record["outcome"] == "<dict>"


def test_long_strings_truncated(capsys):
    logs.info("long", outcome="x" * 500)
    record = read_record(capsys)
    assert len(record["outcome"]) <= logs.MAX_STRING_LENGTH + 1


def test_context_and_registered_fields(capsys):
    logs.set_context(module="08-ehr-data", deployment="demo")
    logs.register_safe_fields("table_name")
    logs.info("ready", table_name="careconnect-demo-08-patients")
    record = read_record(capsys)
    assert record["module"] == "08-ehr-data"
    assert record["table_name"] == "careconnect-demo-08-patients"


def test_reserved_fields_cannot_be_overridden(capsys):
    logs.set_context(event="fake", timestamp="1970-01-01T00:00:00Z")
    logs.info("real_event", level="DEBUG")
    record = read_record(capsys)
    assert record["event"] == "real_event"
    assert record["level"] == "INFO"
