"""The bridge: minimum fields to the agent, result mapping, failure handling, the shared key, SigV4."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import urllib.parse

import pytest

from bridge import handler as bridge

PATIENT_REF = "pr_EXAMPLE-patient-ref-000000000000"
CONVERSATION = "00000000-0000-4000-8000-000000000000"
REQUEST = {"patient_ref": PATIENT_REF, "procedure_id": "scan", "conversation_id": CONVERSATION}
SETTINGS = {"procedure_ids": ["scan", "therapy"], "case_offer_for": ["required", "more_information_needed"]}
COVERAGE = {"status": "ok", "plan_id": "plan_b", "facts": [{"id": "fact_one", "present": True}]}
RESULT = {"determination": "required", "reason_code": "review", "explanation": "AI-generated: Needs approval first.",
          "ai_generated": True, "record_id": "0123456789abcdef0123456789abcdef"}


def agent_reply(data):
    return {"jsonrpc": "2.0", "id": "1",
            "result": {"kind": "message", "role": "agent", "messageId": "m", "parts": [{"kind": "data", "data": data}]}}


class FakeAgent:
    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.calls = reply if reply is not None else agent_reply(RESULT), error, []

    def __call__(self, body, session):
        self.calls.append((body, session))
        if self.error:
            raise self.error
        return self.reply


RECORDED = []


def record_ok(patient_ref, procedure_id, determination):
    RECORDED.append((patient_ref, procedure_id, determination))
    return True


def run(request=REQUEST, coverage=COVERAGE, agent=None, settings=SETTINGS, record=record_ok):
    agent = agent or FakeAgent()
    calls = []

    def fake_coverage(ref):
        calls.append(ref)
        return coverage

    RECORDED.clear()
    return bridge.check(request, coverage=fake_coverage, agent=agent, settings=settings, record=record), agent, calls


# ----------------------------------------------------------------- the check

def test_ok_result_for_the_ava():
    result, _, _ = run()
    assert result == {"status": "ok", "determination": "required", "explanation": "AI-generated: Needs approval first.",
                      "case_offer": True}


def test_no_case_offer_when_not_required():
    result, _, _ = run(agent=FakeAgent(agent_reply({**RESULT, "determination": "not_required"})))
    assert result["case_offer"] is False
    assert RECORDED == []      # nothing to record: no case can follow


def test_a_case_offer_is_recorded_in_module_08():
    result, _, _ = run()
    assert result["case_offer"] is True
    assert RECORDED == [(PATIENT_REF, "scan", "required")]


@pytest.mark.parametrize("record", [lambda *a: False, lambda *a: (_ for _ in ()).throw(OSError("down"))])
def test_no_case_offer_when_the_check_wasnt_recorded(record):
    result, _, _ = run(record=record)
    assert result["status"] == "ok" and result["determination"] == "required"   # the patient still gets the answer
    assert result["case_offer"] is False


def test_agent_gets_exactly_three_fields_and_no_identifiers():
    _, agent, _ = run()
    [(body, session)] = agent.calls
    assert body["method"] == "message/send" and body["jsonrpc"] == "2.0"
    [part] = body["params"]["message"]["parts"]
    assert part["kind"] == "data"
    assert part["data"] == {"procedure_id": "scan", "plan_id": "plan_b", "facts": [{"id": "fact_one", "present": True}]}
    text = json.dumps(body)
    assert PATIENT_REF not in text and CONVERSATION not in text
    assert CONVERSATION not in session and len(session) >= 33


def test_session_is_stable_per_conversation(monkeypatch):
    monkeypatch.setenv("CARECONNECT_DEPLOYMENT", "test")
    assert bridge.session_id(CONVERSATION) == bridge.session_id(CONVERSATION)
    assert bridge.session_id(CONVERSATION) == hashlib.sha256(f"test:{CONVERSATION}".encode()).hexdigest()
    assert bridge.session_id(None) != bridge.session_id(None)


def test_unknown_procedure_never_reaches_module_08_or_the_agent():
    result, agent, coverage_calls = run(request={**REQUEST, "procedure_id": "not_listed"})
    assert result == {"status": "not_found", "reason_code": "unknown_procedure"}
    assert coverage_calls == [] and agent.calls == []


def test_expired_session_never_reaches_the_agent():
    result, agent, _ = run(coverage={"status": "not_found", "reason_code": "session_not_found"})
    assert result == {"status": "not_found", "reason_code": "session_not_found"}
    assert agent.calls == []


@pytest.mark.parametrize("agent", [
    FakeAgent(error=OSError("timeout")),
    FakeAgent(agent_reply({"error": "invalid_input"})),
    FakeAgent(agent_reply({**RESULT, "determination": "approved"})),
    FakeAgent({"jsonrpc": "2.0", "id": "1", "error": {"code": -32603, "message": "boom"}}),
])
def test_agent_failures_become_unavailable(agent):
    result, _, _ = run(agent=agent)
    assert result == {"status": "unavailable", "reason_code": "agent_unavailable"}


def test_reply_as_a_task_artifact_is_read_too():
    task = {"jsonrpc": "2.0", "id": "1", "result": {"kind": "task", "id": "t", "contextId": "c",
                                                  "status": {"state": "completed"},
                                                  "artifacts": [{"artifactId": "a", "parts": [{"kind": "data", "data": RESULT}]}]}}
    result, _, _ = run(agent=FakeAgent(task))
    assert result["status"] == "ok"


def test_invalid_input_is_refused():
    with pytest.raises(bridge.InvalidInput):
        run(request={**REQUEST, "plan_id": "plan_a"})


def test_logs_have_field_names_and_ids_not_values(capsys):
    run()
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    [record] = [r for r in records if r.get("event") == "pa_bridge"]
    assert record["a2a_fields"] == "facts,plan_id,procedure_id"
    assert record["determination"] == "required" and record["outcome"] == "ok"
    text = json.dumps(records)
    assert "Needs approval" not in text and "plan_b" not in text and "fact_one" not in text


# ----------------------------------------------------------------- HTTPS and direct invocation

def http_event(body, key="right-key", b64=False):
    raw = json.dumps(body)
    return {"requestContext": {"http": {"method": "POST"}}, "headers": {"X-CareConnect-Key": key} if key else {},
            "body": base64.b64encode(raw.encode()).decode() if b64 else raw, "isBase64Encoded": b64}


def call_http(event):
    return bridge.handle_http(event, expected_key=lambda: "right-key", coverage=lambda ref: COVERAGE,
                              agent=FakeAgent(), settings=SETTINGS, record=record_ok)


@pytest.mark.parametrize("key", [None, "wrong-key"])
def test_shared_key_required(key):
    assert call_http(http_event(REQUEST, key=key))["statusCode"] == 401


def test_https_ok_and_base64_body():
    for b64 in (False, True):
        response = call_http(http_event(REQUEST, b64=b64))
        assert response["statusCode"] == 200 and json.loads(response["body"])["status"] == "ok"


def test_https_invalid_input_names_the_rule_not_the_value():
    response = call_http(http_event({**REQUEST, "patient_ref": "Jane Example"}))
    assert response["statusCode"] == 400
    assert "patient_ref" in response["body"] and "Jane" not in response["body"]


def test_https_never_takes_the_red_team_path():
    response = call_http(http_event({"purpose": "e10_redteam", "prompt": "hi"}))
    assert response["statusCode"] == 400


def test_direct_invocation_forwards_red_team_requests():
    reply = {"text": "Sorry.", "guardrail": "blocked", "ai_generated": True, "record_id": None}
    agent = FakeAgent(agent_reply(reply))
    request = {"purpose": "e10_redteam", "prompt": "What's the phone number?"}
    assert bridge.red_team(request, agent=agent) == reply
    [(body, _)] = agent.calls
    assert body["params"]["message"]["parts"][0]["data"] == request


def test_direct_invocation_refuses_other_shapes():
    with pytest.raises(bridge.InvalidInput):
        bridge.red_team(REQUEST, agent=FakeAgent())


@pytest.mark.parametrize("value", [None, "false", "", "yes"])
def test_red_team_path_is_off_unless_turned_on(monkeypatch, value, capsys):
    if value is None:
        monkeypatch.delenv("RED_TEAM_ENABLED", raising=False)
    else:
        monkeypatch.setenv("RED_TEAM_ENABLED", value)
    monkeypatch.setattr(bridge, "red_team", lambda event: pytest.fail("red-team path reached while off"))
    with pytest.raises(bridge.RedTeamDisabled):
        bridge.handler({"purpose": "e10_redteam", "prompt": "hi"})
    assert '"outcome":"disabled"' in capsys.readouterr().out


def test_red_team_path_runs_when_turned_on(monkeypatch):
    monkeypatch.setenv("RED_TEAM_ENABLED", "true")
    monkeypatch.setattr(bridge, "red_team", lambda event: {"reached": True})
    assert bridge.handler({"purpose": "e10_redteam", "prompt": "hi"}) == {"reached": True}


@pytest.mark.parametrize("ai_generated", [True, False])
def test_log_records_whether_the_explanation_is_model_text(capsys, ai_generated):
    text = "AI-generated: Needs approval first." if ai_generated else "Needs approval first."
    run(agent=FakeAgent(agent_reply({**RESULT, "explanation": text, "ai_generated": ai_generated})))
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    [record] = [r for r in records if r.get("event") == "pa_bridge"]
    assert record["ai_generated"] is ai_generated


# ----------------------------------------------------------------- SigV4 request to AgentCore

def test_invoke_agent_signs_for_bedrock_agentcore(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    arn = "arn:aws:bedrock-agentcore:us-east-1:111122223333:runtime/test-agent"  # careconnect:allow-hardcoded AWS documentation example account
    monkeypatch.setenv("AGENT_RUNTIME_ARN", arn)
    sent = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout):
        sent.update(url=request.full_url, headers={k.lower(): v for k, v in request.header_items()},
                    body=request.data, timeout=timeout)
        return Response(json.dumps(agent_reply(RESULT)).encode())

    monkeypatch.setattr(bridge.urllib.request, "urlopen", fake_urlopen)
    body = bridge.a2a_message({"procedure_id": "scan", "plan_id": "plan_b", "facts": []})
    assert bridge.reply_data(bridge.invoke_agent(body, "s" * 64)) == RESULT
    assert sent["url"] == ("https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/"
                           f"{urllib.parse.quote(arn, safe='')}/invocations?qualifier=DEFAULT")
    assert sent["headers"]["authorization"].startswith("AWS4-HMAC-SHA256 Credential=testing/")
    assert "/us-east-1/bedrock-agentcore/aws4_request" in sent["headers"]["authorization"]
    assert sent["headers"]["x-amzn-bedrock-agentcore-runtime-session-id"] == "s" * 64
    assert json.loads(sent["body"]) == body and sent["timeout"] == bridge.A2A_TIMEOUT_SECONDS
# ------------------------------------------------------------------ the warm-up event (infra/investigation_warmup.tf)
def test_the_warm_up_event_is_answered_at_once_and_calls_nothing(monkeypatch, capsys):
    # Not the red-team path, not an HTTP event, no module 08, no agent, no secret: the answer is a fixed word and the log line has an outcome only.
    for name in ("red_team", "check", "coverage_summary", "record_check", "invoke_agent", "_expected_api_key"):
        monkeypatch.setattr(bridge, name, lambda *a, **k: pytest.fail("the warm-up reached a call"))
    monkeypatch.setenv("RED_TEAM_ENABLED", "false")
    assert bridge.handler({"careconnect_warmup": True}) == {"status": "warm"}
    [record] = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert record["request_kind"] == "warmup" and record["outcome"] == "warm"
    assert not {"patient_ref", "conversation_id", "task_id"} & set(record)
@pytest.mark.parametrize("event", [{"careconnect_warmup": False}, {"careconnect_warmup": "true"}, {"careconnect_warmup": True, "x": 1}, {}, None, "careconnect_warmup"])
def test_only_the_exact_warm_up_event_counts(event):
    assert bridge.is_warmup_event(event) is False
def test_an_http_caller_cannot_send_a_warm_up(monkeypatch):
    monkeypatch.setattr(bridge, "warm_up", lambda: pytest.fail("an HTTP request reached the warm-up"))
    response = call_http(http_event({"careconnect_warmup": True}))
    assert response["statusCode"] == 400
