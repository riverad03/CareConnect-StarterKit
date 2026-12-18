"""Intake: from the structured facts to one of three answers, before any model is involved.
    legacy    the procedure and plan aren't in the investigation's scope: keep the existing v1 path.
    complete  every needed fact is verified true or false: the caller sends these facts to the
              specialist (the existing A2A call), which runs the existing rules. No task is
              written, no document is read, no model is called, no one is asked to review.
    task      a needed fact is unknown, stale or conflicting: one task is admitted (or the
              existing one is returned) and the caller answers "pending". Conflicting facts go
              straight to a person; a model never arbitrates between authoritative records.
Nothing here calls a model or reads a document.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional
from .coordinator import Coordinator
from .engine import Engine
from .store import Task
@dataclass(frozen=True)
class Intake:
    kind: str                                  # legacy | complete | task
    facts: tuple[dict, ...] = ()               # when complete: {id, present} facts for the specialist's pa_request
    task: Optional[Task] = None                # when task
    created: bool = False                      # when task: False means this question already had one
    stale: tuple[str, ...] = ()
def intake(coordinator: Coordinator, engine: Engine, *, tenant: str, subject_key: str, procedure_id: str, plan_id: str,
           statuses: Iterable[dict], policy_version: str, now: datetime, ttl_seconds: int) -> Intake:
    if not coordinator.supports(procedure_id, plan_id):
        return Intake("legacy")
    outcome = coordinator.evaluate(procedure_id, plan_id, statuses, now)
    if outcome.kind == "complete":
        return Intake("complete", facts=outcome.facts)
    if len(outcome.unresolved) != 1:
        # One criterion per task. The scenario supports one criterion per rule, so this is a configuration error.
        raise ValueError("expected exactly one unresolved criterion")
    admission = engine.admit(tenant=tenant, subject_key=subject_key, procedure_id=procedure_id, plan_id=plan_id,
                             criterion_id=outcome.unresolved[0], policy_version=policy_version, outcome_kind=outcome.kind,
                             now=now, ttl_seconds=ttl_seconds)
    return Intake("task", task=admission.task, created=admission.created, stale=outcome.stale)
