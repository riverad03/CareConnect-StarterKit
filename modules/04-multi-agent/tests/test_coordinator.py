"""Coordinator (spec 04-evidence-investigation, task 1.5; tests T02, T03, T04).
Uses the small fictional rule set in conftest, never the scenario pack (E2).
The coordinator never evaluates policy: when the facts are complete it returns the verified
facts and the specialist's existing rules decide. So the tests that expect "complete" also run
the rules on those facts, and each shows the coordinator itself made no rules call.
"""
from __future__ import annotations
import itertools
from datetime import datetime, timezone
import pytest
from conftest import CONFIG
from agent.rules import Rules, UnknownProcedure
from investigation.coordinator import Coordinator, Criterion, statuses_from_ehr
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
FRESH = "2026-09-01"
def fact(status, as_of=FRESH, criterion_id="fact_one"):
    return {"criterion_id": criterion_id, "status": status, "source": "none" if status == "unknown" else "structured",
            "as_of": None if status == "unknown" else as_of}
@pytest.fixture
def coordinator() -> Coordinator:
    # In CONFIG, "scan" on plan_b is "required unless fact_one" (then "not_required").
    return Coordinator(Rules.from_config(CONFIG), [Criterion("fact_one", "scan", "plan_b", freshness_days=365)])
@pytest.fixture
def rules_calls(monkeypatch) -> list:
    """Records every call to the existing rules, so a test can show they were not made."""
    calls: list = []
    original = Rules.decide
    def spy(self, procedure_id, plan_id, facts):
        calls.append((procedure_id, plan_id, facts))
        return original(self, procedure_id, plan_id, facts)
    monkeypatch.setattr(Rules, "decide", spy)
    return calls
# ------------------------------------------------------------------ scope (T02: bypass controls)
def test_only_the_configured_procedure_and_plan_are_supported(coordinator):
    assert coordinator.supports("scan", "plan_b")
    # The other plan, other procedures and an unknown plan keep the existing path.
    assert not coordinator.supports("scan", "plan_a")
    assert not coordinator.supports("surgery", "plan_b")
    assert not coordinator.supports("scan", "no_such_plan")
def test_a_rule_with_no_dependency_needs_no_criteria(coordinator):
    assert coordinator.required_criteria("scan", "plan_a") == []
    assert coordinator.required_criteria("surgery", "plan_a") == []
def test_the_needed_criterion_comes_from_the_rule(coordinator):
    assert coordinator.required_criteria("scan", "plan_b") == ["fact_one"]
def test_unknown_procedure_is_refused(coordinator):
    with pytest.raises(UnknownProcedure):
        coordinator.required_criteria("no_such_procedure", "plan_b")
# ------------------------------------------------------------------ T03: verified facts, no investigation
def specialist_answer(coordinator, outcome, procedure_id="scan", plan_id="plan_b"):
    """What the specialist does with the coordinator's facts: the existing rules, unchanged."""
    d = coordinator.rules.decide(procedure_id, plan_id, list(outcome.facts))
    return d.determination, d.reason_code
def test_verified_true_is_complete_and_the_rules_say_not_required(coordinator, rules_calls):
    outcome = coordinator.evaluate("scan", "plan_b", [fact("true")], NOW)
    assert outcome.kind == "complete" and outcome.unresolved == ()
    assert outcome.facts == ({"id": "fact_one", "present": True},)
    assert rules_calls == []                       # the coordinator did not evaluate policy
    assert specialist_answer(coordinator, outcome) == ("not_required", "documented")
def test_verified_false_is_complete_and_the_rules_say_required(coordinator, rules_calls):
    outcome = coordinator.evaluate("scan", "plan_b", [fact("false")], NOW)
    assert outcome.kind == "complete" and outcome.facts == ({"id": "fact_one", "present": False},)
    assert rules_calls == []
    assert specialist_answer(coordinator, outcome) == ("required", "review")
def test_a_fact_with_no_configured_window_is_never_fresh():
    # Fail closed: without a criterion (and so without a freshness window) a true or false isn't trusted.
    bare = Coordinator(Rules.from_config(CONFIG), [])
    assert bare.evaluate("scan", "plan_b", [fact("true")], NOW).kind == "needs_investigation"
def test_a_rule_with_no_dependency_is_complete_without_any_status(coordinator):
    # Not a supported scope, but the coordinator is still correct if asked: nothing to fetch, nothing unknown.
    outcome = coordinator.evaluate("scan", "plan_a", [], NOW)
    assert outcome.kind == "complete" and outcome.facts == ()
    assert specialist_answer(coordinator, outcome, plan_id="plan_a") == ("not_required", "covered")
def test_facts_the_rule_does_not_need_are_never_passed_on(coordinator):
    outcome = coordinator.evaluate("scan", "plan_b", [fact("true"), fact("conflicting", criterion_id="fact_two")], NOW)
    assert outcome.kind == "complete"
    assert outcome.facts == ({"id": "fact_one", "present": True},)
# ------------------------------------------------------------------ T04: unknown is never a negative
def test_unknown_needs_investigation_and_makes_no_decision(coordinator, rules_calls):
    outcome = coordinator.evaluate("scan", "plan_b", [fact("unknown")], NOW)
    assert outcome.kind == "needs_investigation" and outcome.facts == ()
    assert outcome.unresolved == ("fact_one",)
    assert rules_calls == []
def test_a_missing_record_is_unknown_not_false(coordinator, rules_calls):
    outcome = coordinator.evaluate("scan", "plan_b", [], NOW)
    assert outcome.kind == "needs_investigation" and outcome.unresolved == ("fact_one",)
    assert rules_calls == []
def test_conflicting_goes_to_a_person_not_a_model(coordinator, rules_calls):
    outcome = coordinator.evaluate("scan", "plan_b", [fact("conflicting")], NOW)
    assert outcome.kind == "needs_reconciliation" and outcome.facts == ()
    assert outcome.unresolved == ("fact_one",)
    assert rules_calls == []
# ------------------------------------------------------------------ stale and inapplicable data
@pytest.mark.parametrize("as_of", ["2025-01-01", None, "not-a-date", "2026-12-01", 20260901],
                         ids=["older_than_window", "no_date", "bad_date", "future_date", "wrong_type"])
@pytest.mark.parametrize("status", ["true", "false"])
def test_stale_or_inapplicable_facts_are_set_aside(coordinator, rules_calls, status, as_of):
    record = fact(status)
    record["as_of"] = as_of
    outcome = coordinator.evaluate("scan", "plan_b", [record], NOW)
    assert outcome.kind == "needs_investigation" and outcome.stale == ("fact_one",)
    assert rules_calls == []
def test_the_window_edge_is_still_fresh(coordinator):
    assert coordinator.evaluate("scan", "plan_b", [fact("true", as_of="2025-10-27")], NOW).kind == "complete"
    assert coordinator.evaluate("scan", "plan_b", [fact("true", as_of="2025-10-26")], NOW).kind == "needs_investigation"
def test_a_bad_status_is_refused(coordinator):
    with pytest.raises(ValueError):
        coordinator.evaluate("scan", "plan_b", [{**fact("true"), "status": "yes"}], NOW)
# ------------------------------------------------------------------ no second policy matrix
RULESETS = [CONFIG, {**CONFIG, "rules": {
    "scan": {"plan_a": {"determination": "required", "reason": "review",
                        "unless": {"fact": "fact_two", "determination": "not_required", "reason": "documented"}},
             "plan_b": {"determination": "not_required", "reason": "covered"}},
    "surgery": {"plan_a": {"determination": "more_information_needed", "reason": "notes",
                           "unless": {"fact": "fact_one", "determination": "not_required", "reason": "documented"}}}}}]
@pytest.mark.parametrize("cfg", RULESETS, ids=["conftest", "other"])
def test_required_criteria_always_agree_with_the_rules(cfg):
    """For every procedure and plan, the decision depends on the needed criteria and on nothing else,
    and the facts the coordinator hands over give exactly Rules.decide's answer for the full facts.
    If rules.py ever grows a way to depend on another fact, this fails instead of the coordinator
    quietly diverging."""
    rules = Rules.from_config(cfg)
    all_facts = ["fact_one", "fact_two", "fact_three"]
    for procedure_id, plan_id in itertools.product(rules.procedures, ["plan_a", "plan_b", "plan_c"]):
        needed = Coordinator(rules, []).required_criteria(procedure_id, plan_id)
        coordinator = Coordinator(rules, [Criterion(f, procedure_id, plan_id, freshness_days=365) for f in needed])
        assert set(needed) <= set(all_facts)
        for values in itertools.product([True, False], repeat=len(all_facts)):
            present = dict(zip(all_facts, values))
            full = rules.decide(procedure_id, plan_id, [{"id": f, "present": v} for f, v in present.items()])
            only_needed = rules.decide(procedure_id, plan_id, [{"id": f, "present": present[f]} for f in needed])
            assert full == only_needed
            statuses = [fact("true" if present[f] else "false", criterion_id=f) for f in needed]
            outcome = coordinator.evaluate(procedure_id, plan_id, statuses, NOW)
            assert outcome.kind == "complete"
            assert rules.decide(procedure_id, plan_id, list(outcome.facts)) == full
# ------------------------------------------------------------------ configuration
def test_a_scope_whose_rule_needs_an_unconfigured_criterion_is_refused():
    # plan_b's rule needs fact_one, but only fact_two is configured for it: fail at start, not at decision time.
    with pytest.raises(ValueError, match="fact_one"):
        Coordinator(Rules.from_config(CONFIG), [Criterion("fact_two", "scan", "plan_b", freshness_days=365)])
def test_a_criterion_for_an_unconfigured_procedure_is_refused():
    with pytest.raises(ValueError, match="isn't configured"):
        Coordinator(Rules.from_config(CONFIG), [Criterion("fact_one", "no_such_procedure", "plan_b", freshness_days=365)])
@pytest.mark.parametrize("days", [0, -1, 3651])
def test_freshness_days_must_be_in_range(days):
    with pytest.raises(ValueError, match="freshness_days"):
        Coordinator(Rules.from_config(CONFIG), [Criterion("fact_one", "scan", "plan_b", freshness_days=days)])
def test_from_config_reads_the_investigation_block():
    cfg = {**CONFIG, "investigation": {"criteria": [
        {"id": "fact_one", "procedure_id": "scan", "plan_id": "plan_b", "definition": "A test definition.",
         "source_types": ["note"], "freshness_days": 30}]}}
    coordinator = Coordinator.from_config(cfg)
    assert coordinator.supports("scan", "plan_b") and not coordinator.supports("scan", "plan_a")
    assert coordinator.criteria[0].freshness_days == 30 and coordinator.criteria[0].source_types == ("note",)
def test_without_an_investigation_block_nothing_is_supported():
    coordinator = Coordinator.from_config(CONFIG)
    assert not coordinator.supports("scan", "plan_b")
# ------------------------------------------------------------------ the module 08 adapter
def test_ehr_facts_become_fact_status_records():
    ehr = [{"id": "fact_one", "status": "true", "source": "structured", "as_of": "2026-09-01"}]
    assert statuses_from_ehr(ehr) == [{"criterion_id": "fact_one", "status": "true", "source": "structured", "as_of": "2026-09-01"}]
def test_the_yes_no_shape_is_refused_so_it_cannot_reach_this_path():
    with pytest.raises(ValueError, match="version 2"):
        statuses_from_ehr([{"id": "fact_one", "present": False}])
