"""The AVA's wording comes only from the scenario pack (requirement 1.1, eval E3), and every tool has wording."""

from __future__ import annotations

import re
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
STORY_WORDS = ["refill", "prescription", "appointment booking", "careconnect health", "nurse", "chest pain",
               "lisinopril", "primary care", "lab blood draw", "patient assistant",
               "lab result", "callback", "call back", "clinician"]


def code_files():
    for folder in ("infra", "flows", "src"):
        for path in (MODULE / folder).rglob("*"):
            if path.suffix in (".tf", ".tftpl", ".py") and ".terraform" not in path.parts and ".build" not in path.parts:
                yield path


def test_no_story_wording_in_module_code():
    for path in code_files():
        text = path.read_text(encoding="utf-8").lower()
        # comments may name the pattern; only quoted strings carry wording into the AVA
        quoted = " ".join(re.findall(r'"([^"\\n]*)"', text))
        for word in STORY_WORDS:
            assert word not in quoted, f"{path.relative_to(MODULE)} has story wording '{word}' in a string (it belongs in the scenario pack)"


def test_every_tool_is_worded_by_the_scenario():
    ava_tf = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
    shapes = set(re.findall(r"^    ([a-z_]+) = \{\n      target", ava_tf, re.M))
    # prepare_case is module 08's, added only with module 04 (the delegated check's name comes from the scenario).
    assert shapes == {"get_patient_context", "list_active_medications", "prepare_medication_request",
                      "list_available_slots", "prepare_appointment", "list_diagnostic_reports",
                      "prepare_communication_request", "confirm_change", "request_handoff", "prepare_case"}
    assert "local.tool_texts[tools.key].description" in ava_tf
    assert "local.tool_texts[tools.key].output_instruction" in ava_tf
    # Every tool's wording is the scenario's: step 2's tools, or step 3's delegation texts.
    assert "var.ava_spec.tools," in ava_tf
    assert "description        = var.delegation.check_tool.description" in ava_tf
    assert "prepare_case = var.delegation.case_tool" in ava_tf


def test_ava_gets_only_the_tools_the_scenario_words():
    main_tf = (MODULE / "infra" / "main.tf").read_text(encoding="utf-8")
    ava_tf = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
    assert "enabled_ehr_tools = [for t in local.ehr_tools : t if contains(keys(var.ava_spec.tools), t)]" in main_tf
    assert 'k == "request_handoff" || contains(local.enabled_ehr_tools, k)' in ava_tf.split("all_tool_shapes = merge(", 1)[1].split("local.delegated_tool_shapes", 1)[0]
    # Only the types the AVA's tools use are declared.
    assert "for t in local.candidate_input_types : t" in ava_tf
    assert "for name, props in local.candidate_object_types : name => props" in ava_tf
    # The request topic IDs and labels come from the scenario.
    request_topic = next(line for line in ava_tf.splitlines() if 'name = "RequestTopic"' in line)
    assert "enum = [for t in var.request_topics : t.id]" in request_topic
    assert 'lookup(var.ava_spec.input_types, "topic_id", "")' in request_topic


def test_delegated_tools_only_with_module_04():
    main_tf = (MODULE / "infra" / "main.tf").read_text(encoding="utf-8")
    ava_tf = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
    ssm_tf = (MODULE / "infra" / "ssm.tf").read_text(encoding="utf-8")
    assert 'delegated         = var.delegation != null && local.delegate_action.id != ""' in main_tf
    assert "delegated_tool_shapes = merge({}, [for _ in local.delegation_on : {" in ava_tf
    assert "concat(var.self_service.intents, local.delegated_intents)" in ssm_tf
    # The delegated tools take the patient reference and conversation ID from the flow, never the patient.
    block = ava_tf.split("delegated_tool_shapes = merge({}, [for _ in local.delegation_on : {", 1)[1].split("}]...)", 1)[0]
    assert block.count('patient_ref     = { type = "PatientRef", source = "External" }') == 2
    assert block.count('conversation_id = { type = "ConversationId", source = "External" }') == 2


def test_flow_inputs_come_from_the_flow():
    ava_tf = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
    assert 'direction = "AgentInput"' in ava_tf          # the Start Context declares them
    for line in re.findall(r"(patient_ref|conversation_id) += \{ type = \"[A-Za-z]+\", source = \"([A-Za-z]+)\" \}", ava_tf):
        assert line[1] == "External"


def test_ava_is_published_for_production():
    ava_tf = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
    assert 'status   = "ProductionReady"' in ava_tf
