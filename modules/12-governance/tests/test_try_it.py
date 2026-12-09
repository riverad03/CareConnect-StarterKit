"""Unit tests for the module 12 driver (governance.try_it), with fake AWS clients. No network."""

from __future__ import annotations

import argparse

from governance import try_it

FAKE_ARN = "fake-arn"
OUTPUTS = {
    "genesys_secret_arn": FAKE_ARN,
    "guardrail_id": "gr123", "guardrail_version": "2",
    "ai_audit_log_group": "/careconnect/t/12-governance/ai-actions", "ai_model_id": "test.model-v1",
}
REPLY = "MODEL-REPLY-TEXT-should-never-print"


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in self.values.items()]}


class FakeSecrets:
    def __init__(self, stages):
        self.stages = stages
        self.calls = []

    def describe_secret(self, SecretId):  # noqa: N803
        self.calls.append(("describe_secret", SecretId))
        return {"Name": "careconnect/t/genesys-oauth", "VersionIdsToStages": self.stages}

    def get_secret_value(self, **_):  # the driver must never call this
        raise AssertionError("the driver read the secret value")


class FakeBedrock:
    def __init__(self):
        self.requests = []

    def converse(self, **request):
        self.requests.append(request)
        return {"output": {"message": {"content": [{"text": REPLY}]}}, "stopReason": "end_turn",
                "trace": {"guardrail": {"inputAssessment": {"gr123": {"sensitiveInformationPolicy": {
                    "piiEntities": [{"type": "PHONE", "action": "ANONYMIZED"}]}}}}},
                "usage": {"inputTokens": 20, "outputTokens": 12}}


class FakeLogs:
    def __init__(self):
        self.events = []

    def create_log_stream(self, **_):
        return {}

    def put_log_events(self, logEvents, **_):  # noqa: N803
        self.events.extend(logEvents)
        return {}


class FakeSession:
    def __init__(self, values, stages=None):
        self.clients = {"ssm": FakeSSM(values), "secretsmanager": FakeSecrets(stages if stages is not None else {"v1": ["AWSCURRENT"]}),
                        "bedrock-runtime": FakeBedrock(), "logs": FakeLogs()}

    def client(self, name):
        return self.clients[name]


ARGS = argparse.Namespace(deployment="try", region="test-region")


def test_happy_path_masks_and_prints_ids_only(capsys):
    session = FakeSession(OUTPUTS)
    lines = []
    assert try_it.run(ARGS, session=session, out=lines.append) == 0
    text = "\n".join(lines) + capsys.readouterr().out
    assert "value stored" in text
    assert "guardrail: masked" in text and "outcome: ok" in text
    assert "AI action record: " in text
    # One governed call: the prompt went in guardContent with module 12's guardrail.
    request = session.clients["bedrock-runtime"].requests[0]
    assert request["guardrailConfig"]["guardrailIdentifier"] == "gr123"
    assert "guardContent" in request["messages"][0]["content"][0]
    assert len(session.clients["logs"].events) == 1   # one AI action record
    # Nothing from the prompt or the reply is printed.
    assert "555-010-0142" not in text and "appointment" not in text and REPLY not in text


def test_secret_without_value_is_reported(capsys):
    lines = []
    assert try_it.run(ARGS, session=FakeSession(OUTPUTS, stages={}), out=lines.append) == 1
    assert any("no value yet" in line for line in lines)


def test_missing_outputs_exit_2():
    lines = []
    assert try_it.run(ARGS, session=FakeSession({"guardrail_id": "gr123"}), out=lines.append) == 2
    assert "module 12 isn't deployed for try" in lines[0] and "scripts/try.py 12-governance" in lines[0]


def test_sample_prompt_is_synthetic():
    # A 555-01xx number is reserved for fiction; the prompt carries no story wording.
    assert "555-010-" in try_it.SAMPLE_PROMPT
