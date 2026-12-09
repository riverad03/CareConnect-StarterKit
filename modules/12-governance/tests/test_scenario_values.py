"""Module 12 accepts whatever guardrail wording a scenario gives it (eval E3, scenario swap).

SCENARIO_TFVARS (set by scripts/check_scenario_swap.py) names a JSON file of this
module's Terraform variables, built from a scenario pack. Without it, the tests use
tests/fixtures/scenario.tfvars.json, a deliberately non-healthcare story, so they
also run in a copy of this folder outside the repo. Never reads a scenario pack.

The checks are the Amazon Bedrock CreateGuardrail limits that `terraform validate`
can't see, so a scenario that breaks them fails here instead of at apply.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "scenario.tfvars.json"


def scenario_tfvars() -> dict:
    path = os.environ.get("SCENARIO_TFVARS") or str(FIXTURE)
    return json.loads(Path(path).read_text(encoding="utf-8"))


TFVARS = scenario_tfvars()
GOVERNED = TFVARS["governed_ai"]
TOPIC_NAME = re.compile(r"^[0-9a-zA-Z_\- !?.]{1,100}$")


def test_pii_entities_are_bedrock_type_names():
    assert GOVERNED["pii_entities"]
    for entity in GOVERNED["pii_entities"]:
        assert re.fullmatch(r"[A-Z][A-Z_]*", entity), entity


def test_regexes_are_named_uniquely_and_compile():
    regexes = GOVERNED.get("regexes") or []
    names = [r["name"] for r in regexes]
    assert len(names) == len(set(names))
    for r in regexes:
        assert 1 <= len(r["name"]) <= 100 and 1 <= len(r["pattern"]) <= 500, r["name"]
        assert len(r.get("description", "")) <= 1000, r["name"]
        re.compile(r["pattern"])   # Python's dialect is close enough to catch typos


def test_denied_topics_fit_the_guardrail_limits():
    topics = GOVERNED.get("denied_topics") or []
    assert len(topics) <= 30
    names = [t["name"] for t in topics]
    assert len(names) == len(set(names))
    for t in topics:
        assert TOPIC_NAME.match(t["name"]), t["name"]
        assert 1 <= len(t["definition"]) <= 200, t["name"]
        examples = t.get("examples") or []
        assert len(examples) <= 5 and all(1 <= len(e) <= 100 for e in examples), t["name"]


def test_messages_and_labels_are_set():
    for key in ("blocked_input_message", "blocked_output_message"):
        assert 1 <= len(GOVERNED[key]) <= 500, key
    assert TFVARS["ai_label"].strip()
    assert TFVARS["harness_system_prompt"].strip()
