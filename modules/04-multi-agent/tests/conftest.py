"""Shared fixtures for module 04 tests.

Self-contained: a small fictional rule set built here, never the scenario
pack, so the tests pass in a copy of this folder (copy-out, eval E2).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional

import pytest

from agent.core import Runtime
from agent.rules import Rules

# Fictional procedures, plans and rules for tests only.
CONFIG = {
    "procedures": [{"id": "scan", "label": "a test scan"}, {"id": "therapy", "label": "test therapy"},
                   {"id": "surgery", "label": "test surgery"}],
    "rules": {
        "scan": {
            "plan_a": {"determination": "not_required", "reason": "covered"},
            "plan_b": {"determination": "required", "reason": "review",
                       "unless": {"fact": "fact_one", "determination": "not_required", "reason": "documented"}},
        },
        "surgery": {"plan_a": {"determination": "required", "reason": "review"},
                    "plan_b": {"determination": "more_information_needed", "reason": "notes"}},
    },
    "default_rule": {"determination": "more_information_needed", "reason": "no_coverage"},
    "reasons": {"covered": "Covered without approval.", "review": "Needs approval first.",
                "documented": "Your record already shows it.", "notes": "Needs notes first.",
                "no_coverage": "No coverage to check against."},
    "agent": {"name": "Test PA agent", "description": "Test agent (fictional rules).", "skill": "Check a test procedure",
              "explanation_system": "You explain a result in one sentence."},
    "ai_label": "AI-generated:",
}


@dataclass
class FakeResult:
    text: str
    guardrail: str = "none"
    outcome: str = "ok"
    record_id: str = "0123456789abcdef0123456789abcdef"


@dataclass
class FakeModel:
    reply: Optional[FakeResult] = field(default_factory=lambda: FakeResult("The scan doesn't need approval."))
    error: Optional[Exception] = None
    calls: list = field(default_factory=list)

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.reply


@pytest.fixture
def config() -> dict:
    return json.loads(json.dumps(CONFIG))


@pytest.fixture
def model() -> FakeModel:
    return FakeModel()


@pytest.fixture
def runtime(config, model) -> Runtime:
    return Runtime(rules=Rules.from_config(config), reasons=config["reasons"],
                   explanation_system=config["agent"]["explanation_system"], ai_label=config["ai_label"], model=model)
