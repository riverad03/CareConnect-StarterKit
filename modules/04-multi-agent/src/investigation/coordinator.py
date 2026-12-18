"""The coordinator: decide whether the structured facts are enough, with no model.
It never evaluates policy. When the facts are complete it hands back the verified facts,
and the caller sends them to the specialist (the existing A2A call), which runs the existing
`Rules.decide`. One rules implementation, and A2A stays the way work is delegated.
Evidence investigation (off by default) adds a third answer to the existing check:
"not known yet". The v1 check treats a missing fact as "no". This module keeps
the two apart, and it is the only code that hands facts to the policy rules.
For a supported scope (a procedure and plan the scenario lists, and only those):
- every needed criterion is true or false -> `complete`, with the facts for the specialist.
- a needed criterion is unknown or stale   -> `needs_investigation`; no decision.
- a needed criterion is conflicting        -> `needs_reconciliation`; a person decides.
Any other procedure or plan is outside the scope: `supports()` is False and the caller
keeps the existing v1 path, so nothing about it changes.
Which criteria a rule needs is read from the rule itself (the fact in its "unless"),
so there is no second policy matrix. A test checks that the two always agree.
A fact the rule doesn't need is never read (minimum necessary).
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterable
from agent.rules import Rules
STATUSES = ("true", "false", "unknown", "conflicting")
@dataclass(frozen=True)
class Criterion:
    """One thing the scenario lets the investigation look for, for one procedure and plan."""
    id: str
    procedure_id: str
    plan_id: str
    freshness_days: int
    definition: str = ""
    source_types: tuple[str, ...] = ()
@dataclass(frozen=True)
class Outcome:
    kind: str                       # complete | needs_investigation | needs_reconciliation
    facts: tuple[dict, ...] = ()    # when complete: the {id, present} facts for the specialist's pa_request
    unresolved: tuple[str, ...] = ()  # criteria that are unknown (or stale) or conflicting
    stale: tuple[str, ...] = ()       # criteria whose true/false was set aside as stale or inapplicable
class Coordinator:
    def __init__(self, rules: Rules, criteria: Iterable[Criterion]):
        self.rules = rules
        self.criteria = tuple(criteria)
        for criterion in self.criteria:
            if criterion.procedure_id not in rules.procedures:
                raise ValueError(f"criterion {criterion.id}: procedure {criterion.procedure_id} isn't configured")
            if not 1 <= criterion.freshness_days <= 3650:
                raise ValueError(f"criterion {criterion.id}: freshness_days must be 1 to 3650")
        # A supported scope must have a criterion for everything its rule needs. If it doesn't,
        # the rule would run on a fact nobody can investigate, so refuse to start.
        for procedure_id, plan_id in sorted({(c.procedure_id, c.plan_id) for c in self.criteria}):
            missing = set(self.required_criteria(procedure_id, plan_id)) - {c.id for c in self._scope(procedure_id, plan_id)}
            if missing:
                raise ValueError(f"{procedure_id}/{plan_id}: the rule needs {sorted(missing)}, which aren't configured criteria")
    @classmethod
    def from_config(cls, cfg: dict) -> "Coordinator":
        """cfg is the agent config: the scenario's rules plus its `investigation` block."""
        block = cfg.get("investigation") or {}
        criteria = [Criterion(id=c["id"], procedure_id=c["procedure_id"], plan_id=c["plan_id"],
                              freshness_days=int(c["freshness_days"]), definition=c.get("definition", ""),
                              source_types=tuple(c.get("source_types") or ()))
                    for c in block.get("criteria") or []]
        return cls(Rules.from_config(cfg), criteria)
    # ------------------------------------------------------------------ scope
    def _scope(self, procedure_id: str, plan_id: str) -> list[Criterion]:
        return [c for c in self.criteria if c.procedure_id == procedure_id and c.plan_id == plan_id]
    def supports(self, procedure_id: str, plan_id: str) -> bool:
        """True only for a procedure and plan the scenario lists. Everything else keeps the v1 path."""
        return bool(self._scope(procedure_id, plan_id))
    def required_criteria(self, procedure_id: str, plan_id: str) -> list[str]:
        """The facts this procedure and plan's rule can depend on, read from the rule. Raises UnknownProcedure."""
        if procedure_id not in self.rules.procedures:
            from agent.rules import UnknownProcedure
            raise UnknownProcedure("procedure_id: not a configured procedure")
        rule = (self.rules.rules.get(procedure_id) or {}).get(plan_id) or self.rules.default_rule
        unless = rule.get("unless")
        return [unless["fact"]] if unless else []
    # ------------------------------------------------------------------ the decision
    def evaluate(self, procedure_id: str, plan_id: str, statuses: Iterable[dict], now: datetime) -> Outcome:
        """statuses: fact_status records (criterion_id, status, source, as_of). Only the needed ones are read."""
        needed = self.required_criteria(procedure_id, plan_id)
        by_id = {s["criterion_id"]: s for s in statuses}
        freshness = {c.id: c.freshness_days for c in self._scope(procedure_id, plan_id)}
        effective: dict[str, str] = {}
        stale: list[str] = []
        for criterion_id in needed:
            record = by_id.get(criterion_id)
            status = record["status"] if record else "unknown"   # a missing record is unknown, never false
            if status not in STATUSES:
                raise ValueError("status must be true, false, unknown or conflicting")
            if status in ("true", "false") and not _is_fresh(record.get("as_of"), now, freshness.get(criterion_id, 0)):
                status = "unknown"
                stale.append(criterion_id)
            effective[criterion_id] = status
        conflicting = tuple(c for c in needed if effective[c] == "conflicting")
        if conflicting:
            return Outcome("needs_reconciliation", unresolved=conflicting, stale=tuple(stale))
        unknown = tuple(c for c in needed if effective[c] == "unknown")
        if unknown:
            return Outcome("needs_investigation", unresolved=unknown, stale=tuple(stale))
        # Every needed criterion is a verified true or false. The specialist's existing rules decide.
        return Outcome("complete", facts=tuple({"id": c, "present": effective[c] == "true"} for c in needed))
def _is_fresh(as_of: Any, now: datetime, freshness_days: int) -> bool:
    """A dated, not-future source no older than the window. No date, a bad date or a future date isn't fresh."""
    if not isinstance(as_of, str):
        return False
    try:
        day = date.fromisoformat(as_of)
    except ValueError:
        return False
    age = (now.date() - day).days
    return 0 <= age <= freshness_days
def statuses_from_ehr(facts: Iterable[dict]) -> list[dict]:
    """Module 08's get_coverage_facts_v2 facts ({id, status, source, as_of}) -> fact_status records.
    The v1 shape ({id, present}) is refused: it can't say unknown, so it must never reach this path."""
    records = []
    for fact in facts:
        if set(fact) != {"id", "status", "source", "as_of"}:
            raise ValueError("not a version 2 fact: expected id, status, source and as_of")
        records.append({"criterion_id": fact["id"], "status": fact["status"], "source": fact["source"], "as_of": fact["as_of"]})
    return records
