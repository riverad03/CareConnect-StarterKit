"""The AVA builds from whatever step 2 wording a scenario gives it (eval E3, scenario swap).

SCENARIO_TFVARS (set by scripts/check_scenario_swap.py) names a JSON file of this
module's Terraform variables, built from a scenario pack. Without it, the tests use
tests/fixtures/scenario.tfvars.json, a deliberately non-healthcare story, so they
also run in a copy of this folder outside the repo. Never reads a scenario pack.

The checks mirror infra/main.tf's preconditions and infra/ava.tf's structure:
tools and input types are read from ava.tf, not listed here.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "scenario.tfvars.json"
AVA_TF = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
REQUIRED_TOOLS = {"get_patient_context", "confirm_change", "request_handoff"}


def scenario_tfvars() -> dict:
    path = os.environ.get("SCENARIO_TFVARS") or str(FIXTURE)
    return json.loads(Path(path).read_text(encoding="utf-8"))


TFVARS = scenario_tfvars()
SPEC = TFVARS["ava_spec"]


def tool_blocks() -> dict[str, str]:
    """tool name -> its block in ava.tf's tool_shapes (same pattern as test_story_separation)."""
    body = AVA_TF.split("tool_shapes = {", 1)[1].split("\n  }\n", 1)[0]
    starts = list(re.finditer(r"^    ([a-z_]+) = \{\n      target", body, re.M))
    return {m.group(1): body[m.start():(starts[i + 1].start() if i + 1 < len(starts) else len(body))]
            for i, m in enumerate(starts)}


def input_type_keys() -> dict[str, str]:
    """Input type name (MedicationId) -> the ava_spec.input_types key that words it (medication_id)."""
    return dict(re.findall(r'name = "([A-Za-z]+)".*?lookup\(var\.ava_spec\.input_types, "([a-z_]+)"', AVA_TF))


def test_every_worded_tool_is_known():
    known = set(tool_blocks())
    assert set(SPEC["tools"]) <= known, sorted(set(SPEC["tools"]) - known)


def test_required_tools_are_worded():
    assert REQUIRED_TOOLS <= set(SPEC["tools"])


def test_every_tool_text_is_filled():
    for name, text in SPEC["tools"].items():
        assert text["description"].strip() and text["output_instruction"].strip(), name


def test_every_input_a_worded_tool_takes_is_worded():
    blocks, keys = tool_blocks(), input_type_keys()
    for tool in SPEC["tools"]:
        for type_name in re.findall(r'type = "([A-Za-z]+)", source = "ToolInput"', blocks[tool]):
            key = keys[type_name]
            assert SPEC["input_types"].get(key, "").strip(), f"{tool} takes {type_name}: ava_spec.input_types.{key} is missing"


def test_listed_choices_are_not_empty():
    if "prepare_communication_request" in SPEC["tools"]:
        assert TFVARS.get("request_topics"), "prepare_communication_request needs request_topics"
    if "list_available_slots" in SPEC["tools"]:
        assert TFVARS.get("appointment_services"), "list_available_slots needs appointment_services"
    for topic in TFVARS.get("request_topics") or []:
        assert re.fullmatch(r"[a-z][a-z0-9_]{0,63}", topic["id"]) and topic["label"].strip()


def test_self_service_hands_red_flags_to_a_person():
    self_service = TFVARS["self_service"]
    assert self_service["intents"]
    assert "red_flag" in self_service["handoff_categories"]
    assert {"red_flag", "default"} <= set(self_service["handoff_routes"])
    assert TFVARS.get("red_flags"), "the AVA's red-flag instruction needs red_flags"
