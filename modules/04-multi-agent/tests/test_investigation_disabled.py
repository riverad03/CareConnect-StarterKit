"""Feature off: version 1 is unchanged (spec 04-evidence-investigation, task 1.8; test T01).
Three things are shown:
1. The version 1 bridge and agent give byte-for-byte the same answers as the recorded
   baseline for a whole procedure and plan matrix (tests/fixtures/v1_matrix.json).
2. The version 2 route is off unless INVESTIGATION_ENABLED is a clean true, answers like a
   route that doesn't exist, and runs nothing: no coverage read, no agent call, no record.
3. The bridge still loads and checks when the `investigation` package isn't in its zip.
To record the baseline again (only for a deliberate version 1 change): python tests/test_investigation_disabled.py --write
Self-contained: the rules are conftest's fictional ones, never the scenario pack (E2).
"""
from __future__ import annotations
import base64
import json
import subprocess
import sys
import textwrap
from pathlib import Path
import pytest
from conftest import CONFIG, FakeModel
from agent import core
from agent.core import Runtime
from agent.rules import Rules
from bridge import handler as bridge
MODULE = Path(__file__).resolve().parent.parent
GOLDEN = Path(__file__).resolve().parent / "fixtures" / "v1_matrix.json"
KEY = "test-shared-key"
CONVERSATION = "00000000-0000-4000-8000-000000000000"
PATIENT_REF = "pr_EXAMPLE-patient-ref-000000000000"
SETTINGS = {"procedure_ids": ["scan", "therapy", "surgery"], "case_offer_for": ["required", "more_information_needed"]}
def runtime() -> Runtime:
    cfg = json.loads(json.dumps(CONFIG))
    return Runtime(rules=Rules.from_config(cfg), reasons=cfg["reasons"], explanation_system=cfg["agent"]["explanation_system"],
                   ai_label=cfg["ai_label"], model=FakeModel())
def real_agent(sent: list):
    """The real specialist (rules, explanation, validation) behind the bridge's A2A call, with a fake model."""
    rt = runtime()
    def call(body, session):
        data = body["params"]["message"]["parts"][0]["data"]
        sent.append(data)
        result = core.handle(data, rt_factory=lambda: rt)
        return {"jsonrpc": "2.0", "id": "1", "result": {"kind": "message", "role": "agent", "messageId": "m",
                                                           "parts": [{"kind": "data", "data": result}]}}
    return call
def case_key(procedure, plan, fact):
    return f"{procedure}|{plan}|{fact}"
def matrix() -> dict:
    """Every procedure x plan x fact_one setting through the version 1 bridge and agent."""
    out = {}
    for procedure in ["scan", "therapy", "surgery", "not_a_procedure"]:
        for plan in ["plan_a", "plan_b", "none", "plan_x"]:
            for fact in ["present", "absent", "unlisted"]:
                facts = {"present": [{"id": "fact_one", "present": True}], "absent": [{"id": "fact_one", "present": False}],
                         "unlisted": []}[fact]
                sent: list = []
                recorded: list = []
                result = bridge.check(
                    {"patient_ref": PATIENT_REF, "procedure_id": procedure, "conversation_id": CONVERSATION},
                    coverage=lambda ref, plan=plan, facts=facts: {"status": "ok", "plan_id": plan, "facts": facts},
                    agent=real_agent(sent), settings=SETTINGS,
                    record=lambda ref, proc, det, recorded=recorded: recorded.append((proc, det)) or True)
                out[case_key(procedure, plan, fact)] = {"result": result, "a2a_request": sent, "recorded": recorded}
    # Failures keep their version 1 shape too.
    request = {"patient_ref": PATIENT_REF, "procedure_id": "scan", "conversation_id": CONVERSATION}
    out["coverage_not_found"] = {"result": bridge.check(request, coverage=lambda ref: {"status": "not_found", "reason_code": "session_not_found"},
                                                         agent=real_agent([]), settings=SETTINGS, record=lambda *a: True)}
    def broken(body, session):
        raise TimeoutError("agent timed out")
    out["agent_unavailable"] = {"result": bridge.check(request, coverage=lambda ref: {"status": "ok", "plan_id": "plan_b", "facts": []},
                                                        agent=broken, settings=SETTINGS, record=lambda *a: True)}
    return out
# ------------------------------------------------------------------ 1. the baseline
def test_version_1_matrix_is_identical_to_the_recorded_baseline():
    baseline = json.loads(GOLDEN.read_text(encoding="utf-8"))
    actual = json.loads(json.dumps(matrix()))   # same JSON round trip as the recorded file
    assert len(baseline) == 4 * 4 * 3 + 2
    assert actual == baseline
def test_the_baseline_covers_every_version_1_status():
    statuses = {entry["result"]["status"] for entry in json.loads(GOLDEN.read_text(encoding="utf-8")).values()}
    assert statuses == {"ok", "not_found", "unavailable"}
def test_version_1_still_sends_the_agent_exactly_three_fields():
    for entry in json.loads(GOLDEN.read_text(encoding="utf-8")).values():
        for sent in entry.get("a2a_request", []):
            assert set(sent) == {"procedure_id", "plan_id", "facts"}
            assert all(set(f) == {"id", "present"} for f in sent["facts"])
# ------------------------------------------------------------------ 2. the version 2 route is off
def http_event(route="POST /v2/prior-auth", key=KEY):
    body = json.dumps({"patient_ref": PATIENT_REF, "procedure_id": "scan", "conversation_id": CONVERSATION})
    return {"version": "2.0", "routeKey": route, "requestContext": {"http": {"method": "POST"}},
            "headers": {"x-careconnect-key": key}, "body": base64.b64encode(body.encode()).decode(), "isBase64Encoded": True}
class Counters:
    """Fakes for everything the bridge could touch. A test shows these were never called."""
    def __init__(self):
        self.coverage, self.agent, self.record = [], [], []
    def kwargs(self):
        return {"coverage": lambda ref: self.coverage.append(ref) or {"status": "ok", "plan_id": "plan_b", "facts": []},
                "agent": lambda body, session: self.agent.append(body) or {}, "settings": SETTINGS,
                "record": lambda *a: self.record.append(a) or True}
@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("INVESTIGATION_ENABLED", "INVESTIGATION_VERIFIER_ENABLED", "INVESTIGATION_LIVE_CONNECTORS_ENABLED",
                 "INVESTIGATION_CAP_TOOL_CALLS", "INVESTIGATION_CAP_MODEL_TURNS", "INVESTIGATION_CAP_SECONDS", "INVESTIGATION_CAP_TOKENS"):
        monkeypatch.delenv(name, raising=False)
def call_v2(counters, **event):
    return bridge.handle_http(http_event(**event), expected_key=lambda: KEY, **counters.kwargs())
@pytest.mark.parametrize("value", [None, "false", "0", "", "maybe", "TRUEISH", "enabled"])
def test_version_2_route_is_off_unless_the_flag_is_a_clean_true(monkeypatch, value):
    if value is not None:
        monkeypatch.setenv("INVESTIGATION_ENABLED", value)
    counters = Counters()
    response = call_v2(counters)
    assert response["statusCode"] == 404 and json.loads(response["body"]) == {"error": "not found"}
    # Prohibited: nothing ran.
    assert (counters.coverage, counters.agent, counters.record) == ([], [], [])
def test_version_2_route_needs_the_shared_key_even_when_off():
    counters = Counters()
    response = bridge.handle_http(http_event(key="wrong"), expected_key=lambda: KEY, **counters.kwargs())
    assert response["statusCode"] == 401          # the same answer on or off: nothing is revealed
    assert (counters.coverage, counters.agent, counters.record) == ([], [], [])
def test_an_enabled_route_whose_context_cannot_be_built_is_a_plain_500_and_runs_nothing(monkeypatch):
    monkeypatch.setenv("INVESTIGATION_ENABLED", "true")
    counters = Counters()
    def broken_context():
        raise RuntimeError("no scenario config")
    response = bridge.handle_http(http_event(), expected_key=lambda: KEY, v2_context=broken_context, **counters.kwargs())
    assert response["statusCode"] == 500 and json.loads(response["body"]) == {"error": "internal error"}
    assert (counters.coverage, counters.agent, counters.record) == ([], [], [])
def test_a_bad_option_while_enabled_is_a_configuration_error_not_a_guess(monkeypatch):
    monkeypatch.setenv("INVESTIGATION_ENABLED", "true")
    monkeypatch.setenv("INVESTIGATION_CAP_SECONDS", "forever")
    with pytest.raises(Exception, match="INVESTIGATION_CAP_SECONDS"):
        call_v2(Counters())
@pytest.mark.parametrize("flag", [None, "true"])
def test_the_version_1_route_gives_the_same_answer_whatever_the_flag(monkeypatch, flag):
    if flag:
        monkeypatch.setenv("INVESTIGATION_ENABLED", flag)
    sent: list = []
    event = http_event(route="POST /prior-auth")
    response = bridge.handle_http(event, expected_key=lambda: KEY, agent=real_agent(sent), settings=SETTINGS,
                                  coverage=lambda ref: {"status": "ok", "plan_id": "plan_b", "facts": [{"id": "fact_one", "present": False}]},
                                  record=lambda *a: True)
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == json.loads(GOLDEN.read_text(encoding="utf-8"))["scan|plan_b|absent"]["result"]
# ------------------------------------------------------------------ 3. packaging safety
def test_the_bridge_loads_and_checks_without_the_investigation_package():
    """The bridge's zip ships bridge/, careconnect_lib/ and schemas/ only. Version 1 must not need more."""
    script = textwrap.dedent(f"""
        import sys, json, base64
        sys.path[:0] = [{str(MODULE / 'src')!r}, {str(MODULE / 'lib')!r}]
        sys.modules['investigation'] = None          # an import now raises ImportError, as in the real zip
        sys.modules['agent'] = None
        from bridge import handler as bridge
        def event(route):
            body = json.dumps({{"patient_ref": {PATIENT_REF!r}, "procedure_id": "scan", "conversation_id": {CONVERSATION!r}}})
            return {{"routeKey": route, "requestContext": {{}}, "headers": {{"x-careconnect-key": "k"}},
                     "body": base64.b64encode(body.encode()).decode(), "isBase64Encoded": True}}
        reply = {{"jsonrpc": "2.0", "id": "1", "result": {{"kind": "message", "role": "agent", "messageId": "m", "parts": [{{"kind": "data", "data":
            {{"determination": "required", "reason_code": "review", "explanation": "Needs approval first.", "ai_generated": False}}}}]}}}}
        v1 = bridge.handle_http(event("POST /prior-auth"), expected_key=lambda: "k",
            coverage=lambda r: {{"status": "ok", "plan_id": "plan_b", "facts": []}}, agent=lambda b, s: reply,
            settings={{"procedure_ids": ["scan"], "case_offer_for": []}}, record=lambda *a: True)
        v2 = bridge.handle_http(event("POST /v2/prior-auth"), expected_key=lambda: "k")
        print(v1["statusCode"], v2["statusCode"])
    """)
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-500:]
    assert done.stdout.strip().splitlines()[-1].split() == ["200", "404"]   # the bridge logs JSON lines first
if __name__ == "__main__":   # record the baseline
    if "--write" in sys.argv:
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(json.loads(json.dumps(matrix())), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {GOLDEN}")
