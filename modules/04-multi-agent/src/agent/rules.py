"""The determination: a pure function of the scenario's rules. No model is involved.

The same request always gives the same answer (eval E11). Rule shape, from the
scenario pack (rules[procedure_id][plan_id]):

    {"determination": "required", "reason": "needs_review",
     "unless": {"fact": "<fact_id>", "determination": "not_required", "reason": "documented_condition"}}

A plan missing from a procedure's rules uses default_rule. "unless" applies
when that fact is present.
"""

from __future__ import annotations

from dataclasses import dataclass

DETERMINATIONS = ("not_required", "required", "more_information_needed")


class UnknownProcedure(ValueError):
    """The procedure isn't one the scenario defines. Safe to log (no values)."""


@dataclass(frozen=True)
class Decision:
    determination: str
    reason_code: str


@dataclass(frozen=True)
class Rules:
    rules: dict
    default_rule: dict
    procedures: dict  # procedure_id -> label

    @classmethod
    def from_config(cls, cfg: dict) -> "Rules":
        procedures = {p["id"]: p["label"] for p in cfg["procedures"]}
        rules = cfg.get("rules") or {}
        unknown = sorted(set(rules) - set(procedures))
        if unknown:
            raise ValueError("rules for procedures that aren't defined: " + ", ".join(unknown))
        for rule in [cfg["default_rule"]] + [r for by_plan in rules.values() for r in by_plan.values()]:
            for r in (rule, rule.get("unless") or {"determination": DETERMINATIONS[0]}):
                if r["determination"] not in DETERMINATIONS:
                    raise ValueError(f"unknown determination: {r['determination']}")
        return cls(rules=rules, default_rule=cfg["default_rule"], procedures=procedures)

    def decide(self, procedure_id: str, plan_id: str, facts: list[dict]) -> Decision:
        if procedure_id not in self.procedures:
            raise UnknownProcedure("procedure_id: not a configured procedure")
        present = {f["id"] for f in facts if f.get("present") is True}
        rule = (self.rules.get(procedure_id) or {}).get(plan_id) or self.default_rule
        unless = rule.get("unless")
        if unless and unless["fact"] in present:
            return Decision(unless["determination"], unless["reason"])
        return Decision(rule["determination"], rule["reason"])
