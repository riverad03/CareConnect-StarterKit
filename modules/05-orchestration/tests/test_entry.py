"""The run_triage endpoint: shared key, contract, synchronous run (requirement 1, 5.2)."""

from __future__ import annotations

import json

from conftest import CONV
from triage import entry

KEY = "-".join(["synthetic", "test", "shared", "value"])   # built from parts: never a real credential


def event(body, key=KEY):
    return {"headers": {"X-CareConnect-Key": key} if key else {}, "body": json.dumps(body)}


def call(evt, response=None):
    started = []

    def start_sync(input_json):
        started.append(json.loads(input_json))
        return response or {"status": "SUCCEEDED", "output": json.dumps({"status": "ok", "level": "top"})}

    import os

    os.environ["TRIAGE_FAIL_SAFE_LEVEL"] = "top"
    out = entry.handle_http(evt, start_sync=start_sync, expected_key=lambda: KEY)
    return out["statusCode"], json.loads(out["body"]), started


def test_runs_the_state_machine_with_the_conversation_id_only():
    status, body, started = call(event({"conversation_id": CONV}))
    assert status == 200 and body == {"status": "ok", "level": "top"}
    assert started == [{"conversation_id": CONV}]


def test_wrong_or_missing_key_is_refused_before_anything_runs():
    for key in ("wrong", None):
        status, _, started = call(event({"conversation_id": CONV}, key=key))
        assert status == 401 and started == []


def test_extra_fields_are_refused():
    status, body, started = call(event({"conversation_id": CONV, "patient_text": "synthetic"}))
    assert status == 400 and started == [] and "synthetic" not in json.dumps(body)


def test_failed_execution_answers_error_with_the_fail_safe_level():
    status, body, _ = call(event({"conversation_id": CONV}), response={"status": "FAILED", "error": "x"})
    assert status == 200 and body == {"status": "error", "level": "top"}
