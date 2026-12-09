"""Unit tests for the module 08 driver (ehr.try_it), with fake AWS clients. No network."""

from __future__ import annotations

import argparse
import io
import json

from ehr import try_it

# Synthetic values made up for this test only.
FAMILY, BIRTH = "Zzyzxtest", "1901-02-03"
REF = "pr_" + "T" * 32
FIRST = "Fakefirstname"


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in self.values.items()]}


class FakeLambda:
    def __init__(self, replies, error=None):
        self.replies = list(replies)
        self.calls = []
        self.error = error

    def invoke(self, FunctionName, Payload):  # noqa: N803
        self.calls.append((FunctionName, json.loads(Payload)))
        if self.error:
            return {"FunctionError": "Unhandled",
                    "Payload": io.BytesIO(json.dumps({"errorType": self.error, "errorMessage": FAMILY}).encode())}
        return {"Payload": io.BytesIO(json.dumps(self.replies.pop(0)).encode())}


class FakeSession:
    def __init__(self, values, lam):
        self.clients = {"ssm": FakeSSM(values), "lambda": lam}

    def client(self, name):
        return self.clients[name]


OUTPUTS = {"read_function_name": "careconnect-try-08-read"}


def args(verify_file=None):
    return argparse.Namespace(deployment="try", region="test-region", verify_file=verify_file)


def verify_file(tmp_path, payload=None):
    path = tmp_path / "verify.json"
    path.write_text(json.dumps(payload or {"family_name": FAMILY, "birth_date": BIRTH}))
    return str(path)


def test_match_then_context_prints_statuses_and_counts_only(tmp_path, capsys):
    lam = FakeLambda([{"status": "matched", "patient_ref": REF, "needs_disambiguation": False},
                      {"status": "ok", "first_name": FIRST, "preferred_language": "en-US",
                       "active_medication_count": 3, "upcoming_appointment_count": 1}])
    lines = []
    assert try_it.run(args(verify_file(tmp_path)), session=FakeSession(OUTPUTS, lam), out=lines.append) == 0
    assert lam.calls[0] == ("careconnect-try-08-read",
                            {"operation": "verify_patient", "input": {"family_name": FAMILY, "birth_date": BIRTH}})
    assert lam.calls[1][1] == {"operation": "get_patient_context", "input": {"patient_ref": REF}}
    text = "\n".join(lines) + capsys.readouterr().out
    assert "verify_patient: matched" in text
    assert "get_patient_context: ok; active medications: 3, upcoming appointments: 1" in text
    for value in (FAMILY, BIRTH, REF, FIRST, "en-US"):
        assert value not in text


def test_schema_example_is_the_default_and_no_match_stops(capsys):
    lam = FakeLambda([{"status": "not_found", "reason_code": "not_found", "needs_disambiguation": False}])
    lines = []
    assert try_it.run(args(), session=FakeSession(OUTPUTS, lam), out=lines.append) == 0
    example = json.loads(try_it.EXAMPLE.read_text())
    assert lam.calls == [("careconnect-try-08-read", {"operation": "verify_patient", "input": example})]
    assert "verify_patient: not_found, reason not_found" in lines
    assert "schema example" in lines[0]


def test_invalid_verify_file_is_refused_without_echoing_it(tmp_path):
    lam = FakeLambda([])
    lines = []
    path = verify_file(tmp_path, {"family_name": FAMILY, "birth_date": "03/02/1901"})
    assert try_it.run(args(path), session=FakeSession(OUTPUTS, lam), out=lines.append) == 1
    assert lam.calls == []
    assert "birth_date: pattern" in lines[0] and "1901" not in lines[0] and FAMILY not in lines[0]


def test_function_error_reports_the_type_only(tmp_path):
    lines = []
    lam = FakeLambda([], error="InvalidInput")
    assert try_it.run(args(verify_file(tmp_path)), session=FakeSession(OUTPUTS, lam), out=lines.append) == 1
    assert lines[-1] == "verify_patient: function error (InvalidInput)"
    assert all(FAMILY not in line for line in lines)


def test_missing_outputs_exit_2(tmp_path):
    lines = []
    assert try_it.run(args(verify_file(tmp_path)), session=FakeSession({}, FakeLambda([])), out=lines.append) == 2
    assert "module 08 isn't deployed for try" in lines[0] and "scripts/try.py 08-ehr-data" in lines[0]
