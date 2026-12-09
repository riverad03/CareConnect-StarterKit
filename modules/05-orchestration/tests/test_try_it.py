"""Unit tests for the module 05 driver (triage.try_it): fake SSM, Secrets Manager and a fake Lambda that runs the real handlers."""
from __future__ import annotations

import argparse
import io
import json

from conftest import CONV, FakeModel, runtime
from careconnect_lib.contracts import errors
from triage import entry, steps, try_it

STEPS = "careconnect-try-05-steps"
ENTRY = "careconnect-try-05-entry"
OUTPUTS = {"steps_function_name": STEPS, "entry_function_name": ENTRY, "table_name": "t"}
SHARED_KEY = "k" * 40   # test value only
FAKE_ARN = "fake-arn"


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in self.values.items()]}


class FakeSecrets:
    def __init__(self):
        self.read = []

    def get_secret_value(self, SecretId):  # noqa: N803
        self.read.append(SecretId)
        return {"SecretString": SHARED_KEY}


class FakeLambda:
    """Runs the steps function's request path and the entry function's HTTP path in process."""
    def __init__(self, model=None, sync_output='{"status": "ok", "level": "mid"}'):
        self.model = model or FakeModel()
        self.sync_output = sync_output
        self.calls = []
        self.started = []

    def get_function_configuration(self, FunctionName):  # noqa: N803
        return {"Environment": {"Variables": {"TRIAGE_API_KEY_SECRET_ARN": FAKE_ARN}}}

    def invoke(self, FunctionName, Payload):  # noqa: N803
        event = json.loads(Payload)
        self.calls.append((FunctionName, event))
        if FunctionName == STEPS:
            result = steps.handle(event, rt_factory=lambda: runtime(model=self.model))
        else:
            def start_sync(input_json):
                self.started.append(json.loads(input_json))
                return {"status": "SUCCEEDED", "output": self.sync_output}
            result = entry.handle_http(event, start_sync=start_sync, expected_key=lambda: SHARED_KEY)
        return {"Payload": io.BytesIO(json.dumps(result).encode())}


class FakeSession:
    def __init__(self, values, lam):
        self.secrets = FakeSecrets()
        self.clients = {"ssm": FakeSSM(values), "lambda": lam, "secretsmanager": self.secrets}

    def client(self, name):
        return self.clients[name]


def run(lam, lines, values=OUTPUTS, conversation_id=None):
    session = FakeSession(values, lam)
    code = try_it.run(argparse.Namespace(deployment="try", region="test-region", conversation_id=conversation_id),
                      session=session, out=lines.append)
    return code, session


def test_tier1_sends_a_valid_request_and_prints_outcomes_only():
    lam, lines = FakeLambda(model=FakeModel(reply="Mild symptoms reported.")), []
    code, session = run(lam, lines)
    assert code == 0

    ((name, request),) = lam.calls
    assert name == STEPS
    assert errors(json.loads((try_it.SCHEMAS / "ai_entry_point.request.schema.json").read_text()), request) == []
    assert request["prompt"] == try_it.SAMPLE_PROMPT and request["conversation_id"] is None
    assert lam.model.calls[0]["purpose"] == "triage_summary"   # the governed call the entry point makes
    assert lines[0] == f"guardrail: none; ai_generated: yes; record: {'f' * 32}"
    assert lines[1] == f"note: {len('[AI] Mild symptoms reported.')} characters (AI-generated, not shown)"
    assert session.secrets.read == []   # tier 1 needs no shared key
    text = "\n".join(lines)
    for value in ("Mild symptoms", try_it.SAMPLE_PROMPT, try_it.SAMPLE_CONTEXT, "headache"):
        assert value not in text


def test_tier1_blocked_reply_is_reported_without_its_text():
    lam, lines = FakeLambda(model=FakeModel(reply="BLOCKED MESSAGE", guardrail="blocked")), []
    code, _ = run(lam, lines)
    assert code == 0 and lines[0].startswith("guardrail: blocked; ai_generated: yes")
    assert "BLOCKED MESSAGE" not in "\n".join(lines)


def test_tier2_calls_the_entry_function_as_api_gateway_does(monkeypatch):
    monkeypatch.setenv("TRIAGE_FAIL_SAFE_LEVEL", "top")   # the entry function's environment (infra/lambda.tf)
    lam, lines = FakeLambda(), []
    code, session = run(lam, lines, conversation_id=CONV)
    assert code == 0

    ((name, event),) = lam.calls
    assert name == ENTRY and event["headers"][entry.API_KEY_HEADER] == SHARED_KEY
    assert json.loads(event["body"]) == {"conversation_id": CONV}
    assert lam.started == [{"conversation_id": CONV}]
    assert session.secrets.read == [FAKE_ARN]
    assert lines == [f"conversation {CONV}: triage ok; level mid"]
    assert SHARED_KEY not in "\n".join(lines)


def test_tier2_rejects_a_malformed_conversation_id_before_any_call():
    lam, lines = FakeLambda(), []
    code, _ = run(lam, lines, conversation_id="not-a-uuid")
    assert code == 1 and "run_triage.input" in lines[0] and lam.calls == []


def test_missing_outputs_exit_2():
    lines = []
    code, _ = run(FakeLambda(), lines, values={"table_name": "t"})
    assert code == 2
    assert "module 05 isn't deployed for try" in lines[0] and "scripts/try.py 05-orchestration" in lines[0]
