"""Tests for shared/python/careconnect_lib/bedrock.py (12-governance requirements 8 and 10). No AWS calls."""

from __future__ import annotations

import importlib
import json
import sys
import types
from pathlib import Path

import pytest

# Load the shared helpers as their own package (the source folder has no
# __init__.py; only vendored copies get one), so a module's vendored
# careconnect_lib already imported in a full run can't shadow them.
_pkg = types.ModuleType("shared_cc_lib")
_pkg.__path__ = [str(Path(__file__).resolve().parent.parent / "careconnect_lib")]
sys.modules.setdefault("shared_cc_lib", _pkg)
bedrock = importlib.import_module("shared_cc_lib.bedrock")
config = importlib.import_module("shared_cc_lib.config")

REPO = Path(__file__).resolve().parents[3]
SYNTHETIC_NAME = "Alexandra Testerson"


def response(text="ok", trace=None, stop="end_turn"):
    r = {"output": {"message": {"role": "assistant", "content": [{"text": text}]}}, "stopReason": stop,
         "usage": {"inputTokens": 12, "outputTokens": 3}, "ResponseMetadata": {"RequestId": "6b3f9c2d-8e0a-4f4b-9c7d-1e2f3a4b5c6d"}}
    if trace is not None:
        r["trace"] = {"guardrail": trace}
    return r


MASKED = {"inputAssessment": {"g1": {"sensitiveInformationPolicy": {"piiEntities": [{"type": "NAME", "action": "ANONYMIZED"}]}}}}
BLOCKED = {"inputAssessment": {"g1": {"topicPolicy": {"topics": [{"name": "Diagnosis", "action": "BLOCKED"}]}}}}


class FakeRuntime:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.requests = reply or response(), error, []

    def converse(self, **request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return self.reply


class FakeLogs:
    def __init__(self, fail=False):
        self.fail, self.events, self.streams = fail, [], []

    def create_log_stream(self, logGroupName, logStreamName):
        self.streams.append(logStreamName)

    def put_log_events(self, logGroupName, logStreamName, logEvents):
        if self.fail:
            raise RuntimeError("AccessDenied")
        self.events.extend(json.loads(e["message"]) for e in logEvents)


def model(runtime=None, audit=None, **overrides):
    settings = dict(model_id="us.anthropic.claude-haiku-4-5-20251001-v1:0", guardrail_id="g1", guardrail_version="3",
                    audit_log_group="/careconnect/test/12-governance/ai-actions", module="07-agent-assist", deployment="test")
    settings.update(overrides)
    return bedrock.GovernedModel(client=runtime or FakeRuntime(), logs_client=audit or FakeLogs(), **settings)


def call(m, **kwargs):
    return m.converse(purpose="unit_test", messages=[{"role": "user", "text": f"Summarize the call with {SYNTHETIC_NAME}."}],
                      system="You help nurses.", **kwargs)


# ------------------------------------------------------------------ the request (8.2)

def test_every_request_carries_the_guardrail_and_guards_message_text():
    runtime = FakeRuntime()
    call(model(runtime))
    request = runtime.requests[0]
    assert request["guardrailConfig"] == {"guardrailIdentifier": "g1", "guardrailVersion": "3", "trace": "enabled"}
    # Plain message text is untrusted by default: every input policy checks it.
    assert request["messages"][0]["content"] == [
        {"guardContent": {"text": {"text": f"Summarize the call with {SYNTHETIC_NAME}."}}}]
    assert request["system"] == [{"text": "You help nurses."}]


def test_trusted_parts_are_plain_blocks_and_guard_parts_are_checked():
    runtime = FakeRuntime()
    model(runtime).converse(purpose="unit_test", messages=[{"role": "user", "parts": [
        {"guard": "Patient: my ankles are swollen."}, {"trusted": "<passage>Ask about both legs.</passage>"}]}])
    assert runtime.requests[0]["messages"][0]["content"] == [
        {"guardContent": {"text": {"text": "Patient: my ankles are swollen."}}},
        {"text": "<passage>Ask about both legs.</passage>"}]


@pytest.mark.parametrize("parts", [[{"trusted": "only fixed text"}], [{"text": "unknown key"}],
                                   [{"guard": "x", "trusted": "y"}]])
def test_a_message_without_a_guard_part_or_with_an_unknown_part_is_refused(parts):
    runtime = FakeRuntime()
    with pytest.raises(ValueError):
        model(runtime).converse(purpose="unit_test", messages=[{"role": "user", "parts": parts}])
    assert runtime.requests == []


@pytest.mark.parametrize("missing", ["guardrail_id", "guardrail_version", "audit_log_group", "model_id"])
def test_missing_settings_refuse_before_any_call(missing):  # 8.3
    with pytest.raises(config.MissingSetting, match=missing):
        model(**{missing: ""})


def test_draft_version_is_refused():
    with pytest.raises(config.MissingSetting, match="DRAFT"):
        model(guardrail_version="DRAFT")


def test_from_env_requires_every_setting(monkeypatch):
    for name in ("CARECONNECT_AI_MODEL_ID", "CARECONNECT_GUARDRAIL_ID", "CARECONNECT_GUARDRAIL_VERSION",
                 "CARECONNECT_AI_AUDIT_LOG_GROUP", "CARECONNECT_MODULE", "CARECONNECT_DEPLOYMENT"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(config.MissingSetting, match="CARECONNECT_GUARDRAIL_ID"):
        bedrock.GovernedModel.from_env(client=FakeRuntime(), logs_client=FakeLogs())


# ------------------------------------------------------------------ results (8.4, 8.5)

@pytest.mark.parametrize("trace, stop, expected", [
    (None, "end_turn", "none"),
    (MASKED, "guardrail_intervened", "masked"),
    (BLOCKED, "guardrail_intervened", "blocked"),
    ({}, "guardrail_intervened", "blocked"),
])
def test_guardrail_action_comes_from_the_trace(trace, stop, expected):
    result = call(model(FakeRuntime(response(trace=trace, stop=stop))))
    assert result.guardrail == expected and result.ai_generated is True
    assert result.outcome == ("blocked" if expected == "blocked" else "ok")


def test_blocked_returns_the_guardrail_message():
    message = "I can't help with that here."
    result = call(model(FakeRuntime(response(text=message, trace=BLOCKED, stop="guardrail_intervened"))))
    assert result.text == message and result.outcome == "blocked"


# ------------------------------------------------------------------ audit (10.2, 10.3)

def schema_file() -> dict:
    return json.loads((REPO / "modules" / "12-governance" / "schemas" / "ai_action.schema.json").read_text())


def test_embedded_schema_matches_published_contract():
    assert bedrock.AI_ACTION_SCHEMA == schema_file()


def test_one_valid_record_per_call_with_no_text():
    audit = FakeLogs()
    m = model(audit=audit)
    call(m, conversation_id="0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d")
    call(model(FakeRuntime(response(trace=MASKED, stop="guardrail_intervened")), audit=audit))
    assert len(audit.events) == 2
    for record in audit.events:
        assert bedrock.contracts.errors(schema_file(), record) == []
    first = audit.events[0]
    assert first["outcome"] == "ok" and first["input_tokens"] == 12 and first["bedrock_request_id"]
    assert first["conversation_id"] == "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
    assert audit.events[1]["guardrail"] == "masked"
    assert SYNTHETIC_NAME not in json.dumps(audit.events) and "nurses" not in json.dumps(audit.events)


def test_errors_are_audited_and_reraised():
    audit = FakeLogs()

    class ThrottlingException(Exception):
        pass

    with pytest.raises(ThrottlingException):
        call(model(FakeRuntime(error=ThrottlingException("rate exceeded for Alexandra")), audit=audit))
    (record,) = audit.events
    assert record["outcome"] == "error" and record["error_type"] == "ThrottlingException"
    assert "Alexandra" not in json.dumps(record)


def test_audit_failure_withholds_the_result():
    with pytest.raises(bedrock.AuditWriteError):
        call(model(audit=FakeLogs(fail=True)))


def test_one_stream_per_process_object():
    audit = FakeLogs()
    m = model(audit=audit)
    call(m)
    call(m)
    assert len(audit.streams) == 1 and audit.streams[0].startswith("07-agent-assist/")


def test_logs_hold_no_text(capsys):
    call(model(FakeRuntime(response(text=f"Hello {SYNTHETIC_NAME}"))))
    out = capsys.readouterr().out
    assert "ai_call" in out and SYNTHETIC_NAME not in out and "nurses" not in out
