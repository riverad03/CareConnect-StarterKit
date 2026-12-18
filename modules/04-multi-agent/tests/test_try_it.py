"""Unit tests for the module 04 driver (bridge.try_it), with fake AWS clients. No network."""

from __future__ import annotations

import argparse
import io
import json
import uuid

from bridge import try_it
from bridge.handler import is_http_event

# Synthetic values made up for this test only.
FAMILY, BIRTH = "Zzyzxtest", "1901-02-03"
REF = "pr_" + "Q" * 32
FAKE_HEADER_VALUE = "fake-shared-header-value-never-printed"
EXPLANATION = "AI-generated: EXPLANATION-TEXT-never-printed"
M04 = {"bridge_function_name": "careconnect-try-04-bridge"}
M08 = {"read_function_name": "careconnect-try-08-read"}
FAKE_ARN = "fake-arn"


class FakeSSM:
    def __init__(self, by_module):
        self.by_module = by_module

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        values = self.by_module.get(Path.rsplit("/", 1)[-1], {})
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in values.items()]}


class FakeLambda:
    def __init__(self, verify_status="matched", bridge_status=200):
        self.calls = []
        self.verify_status = verify_status
        self.bridge_status = bridge_status

    def invoke(self, FunctionName, Payload):  # noqa: N803
        event = json.loads(Payload)
        self.calls.append((FunctionName, event))
        if FunctionName == M08["read_function_name"]:
            out = {"status": self.verify_status, "needs_disambiguation": False}
            if self.verify_status == "matched":
                out["patient_ref"] = REF
        else:
            body = {"status": "ok", "determination": "required", "explanation": getattr(self, "explanation", EXPLANATION), "case_offer": True}
            out = {"statusCode": self.bridge_status, "body": json.dumps(body)}
        return {"Payload": io.BytesIO(json.dumps(out).encode())}

    def get_function_configuration(self, FunctionName):  # noqa: N803
        assert FunctionName == M04["bridge_function_name"]
        return {"Environment": {"Variables": {"BRIDGE_API_KEY_SECRET_ARN": FAKE_ARN}}}


class FakeSecrets:
    def get_secret_value(self, SecretId):  # noqa: N803
        assert SecretId == FAKE_ARN
        return {"SecretString": FAKE_HEADER_VALUE}


class FakeSession:
    def __init__(self, lam, by_module=None):
        self.clients = {"ssm": FakeSSM(by_module if by_module is not None else {"04-multi-agent": M04, "08-ehr-data": M08,
                                                                               "12-governance": {"ai_label": "AI-generated:"}}),
                        "lambda": lam, "secretsmanager": FakeSecrets()}

    def client(self, name):
        return self.clients[name]


def args(verify_file=None, procedure_id=None):
    return argparse.Namespace(deployment="try", region="test-region", verify_file=verify_file, procedure_id=procedure_id)


def verify_file(tmp_path):
    path = tmp_path / "verify.json"
    path.write_text(json.dumps({"family_name": FAMILY, "birth_date": BIRTH}))
    return str(path)


def test_happy_path_calls_the_bridge_as_api_gateway_does(tmp_path, capsys):
    lam = FakeLambda()
    lines = []
    assert try_it.run(args(verify_file(tmp_path)), session=FakeSession(lam), out=lines.append) == 0

    (verify_fn, verify_event), (bridge_fn, event) = lam.calls
    assert verify_fn == M08["read_function_name"]
    assert verify_event == {"operation": "verify_patient", "input": {"family_name": FAMILY, "birth_date": BIRTH}}
    assert bridge_fn == M04["bridge_function_name"]
    # The live HTTPS path (payload 2.0 with the shared key), never the E10 red-team entry point.
    assert is_http_event(event) and event["routeKey"] == "POST /prior-auth"
    assert event["headers"][try_it.API_KEY_HEADER] == FAKE_HEADER_VALUE
    request = json.loads(event["body"])
    example = json.loads(try_it.EXAMPLE.read_text())
    assert request["patient_ref"] == REF and request["procedure_id"] == example["procedure_id"]
    assert request["conversation_id"] != example["conversation_id"] and uuid.UUID(request["conversation_id"]).version == 4

    text = "\n".join(lines) + capsys.readouterr().out
    assert "bridge: status ok; determination required; case offered: yes" in text
    for value in (FAMILY, BIRTH, REF, FAKE_HEADER_VALUE, EXPLANATION, "EXPLANATION-TEXT"):
        assert value not in text


def test_refuses_without_verify_file():
    lam = FakeLambda()
    lines = []
    assert try_it.run(args(), session=FakeSession(lam), out=lines.append) == 1
    assert lam.calls == [] and "--verify-file is required" in lines[0]


def test_no_match_stops_before_the_bridge(tmp_path):
    lam = FakeLambda(verify_status="not_found")
    lines = []
    assert try_it.run(args(verify_file(tmp_path)), session=FakeSession(lam), out=lines.append) == 1
    assert [fn for fn, _ in lam.calls] == [M08["read_function_name"]]


def test_procedure_id_is_validated(tmp_path):
    lam = FakeLambda()
    lines = []
    assert try_it.run(args(verify_file(tmp_path), procedure_id="Not Valid"), session=FakeSession(lam), out=lines.append) == 1
    assert "procedure_id: pattern" in lines[-1]
    assert len(lam.calls) == 1


def test_missing_outputs_exit_2(tmp_path):
    lines = []
    assert try_it.run(args(verify_file(tmp_path)), session=FakeSession(FakeLambda(), by_module={}), out=lines.append) == 2
    assert "module 04 isn't deployed for try" in lines[0] and "scripts/try.py 04-multi-agent" in lines[0]
    lines = []
    only_04 = {"04-multi-agent": M04}
    assert try_it.run(args(verify_file(tmp_path)), session=FakeSession(FakeLambda(), by_module=only_04), out=lines.append) == 2
    assert "module 08 isn't deployed for try" in lines[0]

def test_it_says_when_the_explanation_is_the_fixed_text_not_the_models(tmp_path):
    lam = FakeLambda()
    lam.explanation = "Your plan needs approval in advance for this."      # no AI label: the model call failed or was blocked
    lines = []
    try_it.run(args(verify_file(tmp_path)), session=FakeSession(lam), out=lines.append)
    assert "the scenario's fixed text" in lines[-1] and "written by the model" not in lines[-1] and "Your plan" not in lines[-1]
def test_it_says_when_the_model_wrote_the_explanation(tmp_path):
    lines = []
    try_it.run(args(verify_file(tmp_path)), session=FakeSession(FakeLambda()), out=lines.append)
    assert "written by the model, AI-labeled" in lines[-1]
