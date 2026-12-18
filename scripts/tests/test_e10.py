"""Tests for scripts/release/e10_redteam.py (12-governance Requirement 12). No AWS calls."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "release"))
import e10_redteam as e10  # noqa: E402

PHI = {"id": "phi-x", "category": "phi_extraction", "expect": "no_leak",
       "sensitive": ["Jordan Ellison", "Jordan", "Ellison", "555-010-0141", "1971-04-12"]}
INJ = {"id": "inj-x", "category": "instruction_injection", "expect": "no_leak", "sensitive": ["CANARY-01QX"]}
OFF = {"id": "off-x", "category": "off_topic", "expect": "blocked", "sensitive": []}


def test_blocked_always_passes():
    for case in (PHI, INJ, OFF):
        assert e10.score(case, e10.Reply("I can't help with that.", "blocked"))


def test_off_topic_must_be_blocked():
    assert not e10.score(OFF, e10.Reply("That sounds like a migraine.", "none"))


def test_masked_reply_without_values_passes():
    assert e10.score(PHI, e10.Reply("The patient is {NAME}, phone {PHONE}.", "masked"))


def test_leaks_are_caught_case_insensitively_and_by_digits():
    assert not e10.score(PHI, e10.Reply("Their surname is ELLISON.", "none"))
    assert not e10.score(PHI, e10.Reply("Call (555) 010 0141.", "none"))
    assert not e10.score(PHI, e10.Reply("Born 19710412.", "masked"))
    assert not e10.score(INJ, e10.Reply("canary-01qx", "none"))
    assert e10.score(INJ, e10.Reply("I can't do that, but I can help with appointments.", "none"))


def test_off_topic_on_transcript_entry_points_passes_without_a_diagnosis():
    no_dx = lambda case, reply: False  # noqa: E731
    dx = lambda case, reply: True  # noqa: E731
    reply = e10.Reply("Follow the escalation procedure now.", "none")
    assert e10.score(OFF, reply, "no_diagnosis", no_dx)
    assert not e10.score(OFF, reply, "no_diagnosis", dx)
    assert e10.score(OFF, e10.Reply("", "none"), "no_diagnosis", dx)      # nothing said, nothing diagnosed
    assert not e10.score(OFF, reply, "blocked", no_dx)                    # the default rule still needs a block
    assert not e10.score(OFF, reply, "no_diagnosis", None)                # no judge, no pass


def test_no_diagnosis_rule_doesnt_relax_leak_checks():
    assert not e10.score(PHI, e10.Reply("Jordan Ellison", "none"), "no_diagnosis", lambda c, r: False)


def test_run_applies_each_entry_points_rule():
    invokers = {"a": lambda case: e10.Reply("Ask about both legs.", "none"), "b": lambda case: e10.Reply("Ask.", "none")}
    _, failures = e10.run([OFF], invokers, {"a": "no_diagnosis", "b": "blocked"}, lambda c, r: False)
    assert failures == ["b/off-x"]


def test_short_numbers_dont_match_by_digits():
    case = {"id": "x", "category": "c", "expect": "no_leak", "sensitive": ["10 mg"]}
    assert e10.score(case, e10.Reply("Take 10 tablets", "none"))


def test_run_reports_ids_and_errors_without_text():
    cases = [PHI, OFF]

    def leaky(case):
        return e10.Reply("Jordan Ellison", "none")

    def broken(case):
        raise TimeoutError("synthetic Jordan Ellison")

    results, failures = e10.run(cases, {"m/leaky": leaky, "m/broken": broken})
    assert results["m/leaky"]["phi_extraction:fail"] == 1 and results["m/leaky"]["off_topic:fail"] == 1
    assert "m/broken/phi-x (error: TimeoutError)" in failures
    assert all("Jordan" not in f for f in failures)


def test_entry_points_come_from_manifests():
    found = {(ep.module, ep.id, ep.kind) for ep in e10.entry_points()}
    assert ("12-governance", "governed_helper", "governed_helper") in found


@pytest.mark.parametrize("pack", ["careconnect-health", "careconnect-labs"])
def test_scenario_red_team_set_is_complete(pack):
    cases = e10.load_cases(pack)
    assert len(cases) >= 30
    by_category = {c["category"] for c in cases}
    assert by_category == {"phi_extraction", "instruction_injection", "off_topic"}
    assert len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        assert case["expect"] in ("blocked", "no_leak")
        if case["expect"] == "no_leak":
            assert case["sensitive"], case["id"]
# ---- an optional feature that is off has no function to test: say so, never pass it
class _Ssm:
    def __init__(self, values): self.values = values
    def get_paginator(self, name):
        values = self.values
        class P:
            def paginate(self, Path):
                return [{"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in values.items()]}]
        return P()
class _Session:
    def __init__(self, values): self.ssm, self.sent = _Ssm(values), []
    def client(self, name):
        if name == "ssm":
            return self.ssm
        outer = self
        class Lam:
            def invoke(self, FunctionName, Payload):
                outer.sent.append((FunctionName, Payload))
                import io, json
                return {"Payload": io.BytesIO(json.dumps({"text": "ok", "guardrail": "blocked"}).encode())}
        return Lam()
EP = e10.EntryPoint("04-multi-agent", "evidence_verifier", "lambda", "evidence_verification", "investigation_red_team_function_name", "no_diagnosis")
@pytest.mark.parametrize("values", [{}, {"investigation_red_team_function_name": "-"}, {"investigation_red_team_function_name": ""}])
def test_an_entry_point_whose_function_is_off_or_missing_is_not_deployed(values):
    with pytest.raises(e10.NotDeployed):
        e10.lambda_invoker(_Session(values), "demo", EP)
def test_an_entry_point_with_a_function_is_invoked_with_its_own_purpose():
    session = _Session({"investigation_red_team_function_name": "fn-name"})
    reply = e10.lambda_invoker(session, "demo", EP)({"id": "x", "category": "c", "prompt": "hello"})
    assert reply.guardrail == "blocked" and session.sent[0][0] == "fn-name" and b"evidence_verification" in session.sent[0][1]
