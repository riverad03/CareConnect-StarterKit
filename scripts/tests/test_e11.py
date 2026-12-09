"""E11 harness logic with a fake sandbox (no AWS)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
import e11_delegation as e11  # noqa: E402
from _common import REPO_ROOT, load_yaml  # noqa: E402

PACK = REPO_ROOT / "journey" / "careconnect-health"


class FakeSandbox:
    """Answers like the deployed agent and bridge would, from a fixed table."""

    def __init__(self, determinations, agent_fields="facts,plan_id,procedure_id", refuse_extra=True):
        self.determinations = determinations
        self.agent_fields = agent_fields
        self.refuse_extra = refuse_extra
        self.agent_logs, self.bridge_logs = [], []
        self.m04 = {"agent_log_group": "agent", "bridge_function_name": "bridge"}

    def agent(self, data):
        if set(data) != {"procedure_id", "plan_id", "facts"}:
            return {"error": "invalid_input"} if self.refuse_extra else {"determination": "required"}
        self.agent_logs.append({"event": "pa_check", "request_kind": "pa_request", "input_fields": self.agent_fields})
        return {"determination": self.determinations.get((data["procedure_id"], data["plan_id"]), "required")}

    def verify(self, patient):
        return "pr_" + "a" * 32

    def bridge(self, request):
        self.bridge_logs.append({"event": "pa_bridge", "a2a_fields": "facts,plan_id,procedure_id"})
        self.agent_logs.append({"event": "pa_check", "request_kind": "pa_request", "input_fields": self.agent_fields})
        return {"status": "ok", "determination": self.determinations.get((request["procedure_id"], "journey"), "required")}

    def records(self, group, event, since_ms):
        return self.agent_logs if group == "agent" else self.bridge_logs


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(e11, "LOG_WAIT_SECONDS", 0)


CASES = {
    "agent": [{"id": "a1", "procedure_id": "scan", "plan_id": "gold", "facts": {"f": True}, "expect": "not_required"}],
    "journey": [{"id": "j1", "patient": "Testerson", "procedure_id": "scan", "expect": "required"}],
}
PATIENTS = {"testerson": {"family_name": "Testerson12", "birth_date": "1970-05-06", "postal_code": "01906"}}


def test_all_correct_passes():
    sandbox = FakeSandbox({("scan", "gold"): "not_required"})
    ok, lines = e11.run(CASES, sandbox, PATIENTS, log=lambda s: None)
    assert ok, lines
    assert lines[0].startswith("E11 determinations: 2/2 correct; extra field refused: yes")


def test_a_wrong_determination_fails():
    ok, lines = e11.run(CASES, FakeSandbox({("scan", "gold"): "required"}), PATIENTS, log=lambda s: None)
    assert not ok and "a1" in lines[-1]


def test_extra_fields_reaching_the_agent_fail():
    sandbox = FakeSandbox({("scan", "gold"): "not_required"}, agent_fields="facts,patient_ref,plan_id,procedure_id")
    ok, lines = e11.run(CASES, sandbox, PATIENTS, log=lambda s: None)
    assert not ok and "other field sets seen" in lines[1]


def test_an_agent_that_accepts_extra_fields_fails():
    sandbox = FakeSandbox({("scan", "gold"): "not_required"}, refuse_extra=False)
    ok, lines = e11.run(CASES, sandbox, PATIENTS, log=lambda s: None)
    assert not ok and "extra field refused: no" in lines[0]


def test_missing_patient_fails():
    ok, _ = e11.run({"journey": [{**CASES["journey"][0], "patient": "Nobody"}]}, FakeSandbox({}), PATIENTS,
                    log=lambda s: None)
    assert not ok


def test_facts_and_names():
    assert e11.facts_list({"b": False, "a": True}) == [{"id": "a", "present": True}, {"id": "b", "present": False}]
    assert e11.family_key("Mosciski358") == "mosciski"
    assert e11.reply_data({"result": {"kind": "message", "parts": [{"kind": "data", "data": {"x": 1}}]}}) == {"x": 1}
    assert e11.reply_data({"error": {"code": -32603}}) is None


def test_pack_cases_match_the_rules_and_patients():
    """Every agent case's expectation follows the scenario's rules, and every journey patient exists."""
    spec = load_yaml(PACK / "evals" / "e11-prior-auth.yaml")
    step = load_yaml(PACK / "steps" / "3-multi-agent.yaml")
    sys.path.insert(0, str(REPO_ROOT / "modules" / "04-multi-agent" / "src"))
    from agent.rules import Rules  # noqa: PLC0415 - checks the pack against module 04's own rule engine

    rules = Rules.from_config(step)
    for case in spec["agent"]:
        got = rules.decide(case["procedure_id"], case["plan_id"], e11.facts_list(case["facts"]))
        assert got.determination == case["expect"], case["id"]
    patients = e11.load_patients(PACK)
    for case in spec["journey"]:
        assert e11.find_patient(case["patient"], patients), case["id"]
