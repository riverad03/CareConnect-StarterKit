"""The evidence investigation's try driver (spec task 5.9): what it sends, what it prints, and what it never prints."""
from __future__ import annotations
import io
import json
import urllib.error
from types import SimpleNamespace
import pytest
from investigation import try_it
PATIENT_REF = "pr_" + "Q" * 32  # pragma: allowlist secret (a made-up patient reference)
KEY = "k" * 48  # pragma: allowlist secret (a made-up shared key)
TOKEN = "made-up-reviewer-token"  # careconnect:allow-hardcoded: a made-up label for tests  # pragma: allowlist secret
TASK = "tsk_" + "a" * 32
class Lambda:
    def __init__(self, answer):
        self.answer, self.events = answer, []
    def invoke(self, FunctionName, Payload):
        event = json.loads(Payload)
        self.events.append((FunctionName, event))
        if event.get("operation") == "verify_patient":
            body = {"status": "matched", "patient_ref": PATIENT_REF}
        else:
            body = {"statusCode": 200, "body": json.dumps(self.answer)}
        return {"Payload": io.BytesIO(json.dumps(body).encode())}
    def get_function_configuration(self, FunctionName):
        return {"Environment": {"Variables": {"BRIDGE_API_KEY_SECRET_ARN": "arn:secret"}}}  # pragma: allowlist secret (a made-up secret name in a test)
class Session:
    def __init__(self, answer=None, review_url="https://reviews.example"):
        self.lam = Lambda(answer or {})
        self.values = {"04-multi-agent": {"bridge_function_name": "bridge-fn", "review_api_url": review_url}, "08-ehr-data": {"read_function_name": "read-fn"}}
    def client(self, name):
        if name == "lambda":
            return self.lam
        if name == "secretsmanager":
            return SimpleNamespace(get_secret_value=lambda SecretId: {"SecretString": KEY})
        values = self.values
        class Ssm:
            def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):
                module = Path.rsplit("/", 1)[-1]
                return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in values.get(module, {}).items()]}
        return Ssm()
def args(command, tmp_path, **over):
    verify = tmp_path / "v.json"
    verify.write_text(json.dumps({"family_name": "Example", "birth_date": "1970-01-01"}), encoding="utf-8")
    base = {"deployment": "d", "region": "us-east-1", "command": command, "verify_file": str(verify), "procedure_id": "knee_mri", "task_id": TASK,
            "action": "accept_value", "value": "true", "rationale": "The note confirms it."}
    return SimpleNamespace(**{**base, **over})
def test_check_sends_the_version_2_route_with_the_shared_key_and_prints_no_secrets(tmp_path):
    session, lines = Session({"version": 2, "status": "pending_review", "message_id": "pending_review", "task_id": TASK, "case_offer": False}), []
    assert try_it.run(args("check", tmp_path), session=session, out=lines.append) == 0
    fn, event = session.lam.events[-1]
    assert fn == "bridge-fn" and event["routeKey"] == "POST /v2/prior-auth" and event["headers"]["x-careconnect-key"] == KEY
    assert json.loads(event["body"])["patient_ref"] == PATIENT_REF and json.loads(event["body"])["procedure_id"] == "knee_mri"
    printed = "\n".join(lines)
    assert f"task: {TASK}" in printed and "status pending_review" in printed
    assert PATIENT_REF not in printed and KEY not in printed and "Example" not in printed and "1970" not in printed
def test_result_uses_the_result_route_with_a_fresh_patient_ref(tmp_path):
    session = Session({"version": 2, "status": "final", "determination": "not_required", "message_id": "documented", "case_offer": False})
    assert try_it.run(args("result", tmp_path), session=session, out=lambda _: None) == 0
    _, event = session.lam.events[-1]
    assert event["routeKey"] == "POST /v2/prior-auth/result" and json.loads(event["body"])["task_id"] == TASK
class Opener:
    def __init__(self, responses):
        self.responses, self.requests = list(responses), []
    def __call__(self, request, timeout=None):
        self.requests.append(request)
        status, body = self.responses.pop(0)
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(json.dumps(body).encode()))
        return SimpleNamespace(status=200, read=lambda: json.dumps(body).encode(), __enter__=None)
def opener(responses):
    o = Opener(responses)
    class Ctx:
        def __init__(self, r): self.r = r
        def __enter__(self): return self.r
        def __exit__(self, *a): return False
    def call(request, timeout=None):
        return Ctx(o(request, timeout))
    call.requests = o.requests
    return call
def test_the_reviewer_token_comes_from_the_environment_only_and_is_never_printed(tmp_path, monkeypatch):
    monkeypatch.delenv("GENESYS_REVIEWER_TOKEN", raising=False)
    lines = []
    assert try_it.run(args("reviews", tmp_path), session=Session(), out=lines.append, opener=opener([])) == 1
    assert "GENESYS_REVIEWER_TOKEN" in lines[-1]
    monkeypatch.setenv("GENESYS_REVIEWER_TOKEN", TOKEN)
    o = opener([(200, {"reviews": [{"task_id": TASK, "criterion_id": "knee_osteoarthritis", "candidate": "supports_true",
                                     "verifier_status": "supported", "review_version": 1}]})])
    lines = []
    assert try_it.run(args("reviews", tmp_path), session=Session(), out=lines.append, opener=o) == 0
    assert o.requests[0].get_header("Authorization") == f"Bearer {TOKEN}" and o.requests[0].full_url == "https://reviews.example/reviews"
    assert TOKEN not in "\n".join(lines) and TASK in "\n".join(lines)
def test_decide_reads_the_current_review_version_then_sends_the_decision(tmp_path, monkeypatch):
    monkeypatch.setenv("GENESYS_REVIEWER_TOKEN", TOKEN)
    o = opener([(200, {"review_version": 3, "evidence": [], "gaps": []}), (200, {"status": "recorded"})])
    assert try_it.run(args("decide", tmp_path), session=Session(), out=lambda _: None, opener=o) == 0
    sent = json.loads(o.requests[1].data)
    assert o.requests[1].full_url.endswith(f"/reviews/{TASK}/decision") and sent == {"action": "accept_value", "expected_version": 3,
                                                                                       "value": "true", "rationale": "The note confirms it."}
def test_a_refusal_is_shown_by_its_code(tmp_path, monkeypatch):
    monkeypatch.setenv("GENESYS_REVIEWER_TOKEN", TOKEN)
    lines = []
    assert try_it.run(args("view", tmp_path), session=Session(), out=lines.append, opener=opener([(403, {"error": "forbidden"})])) == 1
    assert lines[-1] == "review API: 403 forbidden"
def test_without_the_review_api_it_says_so(tmp_path, monkeypatch):
    monkeypatch.setenv("GENESYS_REVIEWER_TOKEN", TOKEN)
    lines = []
    assert try_it.run(args("reviews", tmp_path), session=Session(review_url="-"), out=lines.append, opener=opener([])) == 1
    assert "isn't deployed" in lines[-1]
