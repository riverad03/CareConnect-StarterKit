"""The front door bot flow renders from whatever step 1 wording a scenario gives it (eval E3, scenario swap).

SCENARIO_TFVARS (set by scripts/check_scenario_swap.py) names a JSON file of this
module's Terraform variables, built from a scenario pack. Without it, the tests use
tests/fixtures/scenario.tfvars.json, a deliberately non-healthcare story, so they
also run in a copy of this folder outside the repo. Never reads a scenario pack.

Renders flows/bot-flow.yaml.tftpl with Terraform's templatefile() through the
render() helper in test_templates.py, the way infra/flows.tf calls it. Skips
without Terraform.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from test_templates import STORY, pytestmark, render, walk  # noqa: F401 - pytestmark skips without terraform

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "scenario.tfvars.json"


def scenario_tfvars() -> dict:
    path = os.environ.get("SCENARIO_TFVARS") or str(FIXTURE)
    return json.loads(Path(path).read_text(encoding="utf-8"))


TFVARS = scenario_tfvars()
VERIFICATION = {"disambiguation_factors": [], "max_attempts": 2, **TFVARS["verification"]}
ALL_FACTORS = list(dict.fromkeys(VERIFICATION["primary_factors"] + VERIFICATION["disambiguation_factors"]))


def bot_variables() -> dict:
    """As infra/flows.tf passes them (queue names get a test suffix; data actions as in test_templates)."""
    return {
        "flow_name": "Scenario Bot", "description": "test",
        "intents": TFVARS["intents"], "fallback_intent": TFVARS["fallback_intent"], "prompts": TFVARS["prompts"],
        "verification": VERIFICATION, "all_factors": ALL_FACTORS,
        "queues": {q["id"]: f"{q['id']} (t)" for q in TFVARS["queues"]},
        "unverified_route_to": TFVARS["unverified_route_to"],
        "data_action_category": STORY["data_action_category"], "data_actions": STORY["data_actions"],
        # As infra/flows.tf builds them.
        "procedure_slot": any(i.get("procedure_templates") for i in TFVARS["intents"]),
        "procedure_items": [{"id": p["id"], "terms": list(dict.fromkeys([p["label"], *p.get("synonyms", [])]))} for p in TFVARS.get("procedures", [])],
    }


@pytest.fixture(scope="module")
def bot(tmp_path_factory):
    return render("bot-flow.yaml.tftpl", bot_variables(), tmp_path_factory.mktemp("scenario_bot"))["digitalBot"]


def test_required_prompts_and_routes_exist():
    # infra/main.tf's required_prompts and unknown_routes preconditions.
    required = ["ask_intent", "intent_retry", "confirm_intent", "not_found_retry", "verified", "handoff"]
    required += [f"ask_{f}" for f in ALL_FACTORS]
    assert [p for p in required if p not in TFVARS["prompts"]] == []
    queues = {q["id"] for q in TFVARS["queues"]}
    routes = [i["route_to"] for i in TFVARS["intents"]] + [TFVARS["fallback_intent"]["route_to"], TFVARS["unverified_route_to"]]
    assert [r for r in routes if r not in queues] == []


def test_every_intent_is_trained_mapped_and_offered(bot):
    nlu = {i["name"]: i for i in bot["settingsNaturalLanguageUnderstanding"]["nluDomainVersion"]["intents"]}
    mapped = {s["intent"]["name"]: s["intent"]["task"]["name"] for s in bot["settingsBotFlow"]["intentSettings"]}
    tasks = {t["task"]["name"] for t in bot["tasks"]}
    for intent in TFVARS["intents"]:
        texts = [u["segments"][0]["text"] for u in nlu[intent["id"]]["utterances"]]
        assert set(intent["samples"]) <= set(texts), intent["id"]
        assert mapped[intent["id"]] in tasks, intent["id"]
    menu = bot["bots"][0]["bot"]["actions"][0]["digitalMenu"]
    buttons = [b["lit"]["value"]["lit"] for b in menu["chooser"]["lit"]["quickReplies"]["lit"]["buttons"]["lit"]]
    assert buttons == [i["label"] for i in TFVARS["intents"]]


def test_every_prompt_placeholder_resolves(bot):
    leftovers = set()
    for node in walk(bot):
        for value in node.values():
            if isinstance(value, str):
                leftovers |= set(re.findall(r"\{[a-z_]+\}", value))
    assert leftovers == set()

def test_procedure_entity_values_are_the_scenarios_ids(bot):
    nlu = bot["settingsNaturalLanguageUnderstanding"]["nluDomainVersion"]
    wanted = [p["id"] for p in TFVARS.get("procedures", [])] if any(i.get("procedure_templates") for i in TFVARS["intents"]) else []
    got = [i["value"] for t in nlu["entityTypes"] for i in t["mechanism"]["items"]]
    assert got == wanted                                   # IDs from the pack's list, never free text
