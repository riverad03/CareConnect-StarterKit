"""The determination is a pure function of the rules (eval E11)."""

from __future__ import annotations

import pytest

from agent.rules import Decision, Rules, UnknownProcedure


def facts(**present):
    return [{"id": k, "present": v} for k, v in present.items()]


@pytest.mark.parametrize("procedure, plan, given, expected", [
    ("scan", "plan_a", [], Decision("not_required", "covered")),
    ("scan", "plan_b", [], Decision("required", "review")),
    ("scan", "plan_b", facts(fact_one=True), Decision("not_required", "documented")),
    ("scan", "plan_b", facts(fact_one=False), Decision("required", "review")),
    ("scan", "plan_a", facts(fact_one=True), Decision("not_required", "covered")),
    ("surgery", "plan_b", facts(fact_one=True), Decision("more_information_needed", "notes")),
    # A plan with no rule for the procedure, and a procedure with no rules at all, use default_rule.
    ("scan", "plan_unknown", [], Decision("more_information_needed", "no_coverage")),
    ("therapy", "plan_a", [], Decision("more_information_needed", "no_coverage")),
])
def test_decisions(config, procedure, plan, given, expected):
    assert Rules.from_config(config).decide(procedure, plan, given) == expected


def test_same_input_same_answer(config):
    rules = Rules.from_config(config)
    answers = {rules.decide("scan", "plan_b", facts(fact_one=True)) for _ in range(50)}
    assert answers == {Decision("not_required", "documented")}


def test_unknown_procedure_is_refused(config):
    with pytest.raises(UnknownProcedure):
        Rules.from_config(config).decide("not_a_procedure", "plan_a", [])


def test_rules_for_undefined_procedure_are_a_config_error(config):
    config["rules"]["ghost"] = {"plan_a": {"determination": "required", "reason": "review"}}
    with pytest.raises(ValueError, match="ghost"):
        Rules.from_config(config)


def test_unknown_determination_is_a_config_error(config):
    config["rules"]["scan"]["plan_a"]["determination"] = "approved"
    with pytest.raises(ValueError, match="determination"):
        Rules.from_config(config)
