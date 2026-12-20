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
    assert "var.delegation.check_tool.description" in ava_tf and "var.investigation_ava.check_tool.description" in ava_tf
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
    assert "delegated_base_shapes = merge({}, [for _ in local.delegation_on : {" in ava_tf
    assert "concat(var.self_service.intents, local.delegated_intents)" in ssm_tf
    # The delegated tools take the patient reference and conversation ID from the flow, never the patient.
    block = ava_tf.split("delegated_base_shapes = merge({}, [for _ in local.delegation_on : {", 1)[1].split("}]...)", 1)[0]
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

# ---- module 04's evidence investigation: the AVA switches to the version 2 tools only when everything lines up
def test_the_version_2_tools_need_real_action_ids_and_the_scenarios_wording():
    main_tf = (MODULE / "infra" / "main.tf").read_text(encoding="utf-8")
    line = next(l for l in main_tf.splitlines() if l.strip().startswith("investigation ") and "var.investigation_ava != null" in l)
    assert "local.delegated" in line                                        # needs the delegation too
    assert '!contains(["", "-"], local.check_v2_action.id)' in line         # "-" is what module 04 publishes while it is off
    assert '!contains(["", "-"], local.result_action.id)' in line
    # A missing output means off, never a crash or a half switch.
    assert 'lookup(local.delegate_outputs, "check_v2_action_id", "-")' in main_tf
def test_version_1_is_what_the_ava_uses_unless_the_switch_is_on():
    ava_tf = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
    assert "target = local.investigation ? local.check_v2_action : local.delegate_action" in ava_tf
    assert 'local.investigation ? "InvestigationCheckResult" : "DelegatedCheckResult"' in ava_tf
    assert "local.investigation ? var.investigation_ava.instructions : var.delegation.instructions" in ava_tf
    # The extra tool and its types exist only with the switch.
    assert "investigation_shapes = merge({}, [for _ in local.investigation_on : {" in ava_tf
    assert "investigation_object_types = merge({}, [for _ in local.investigation_on : {" in ava_tf
    assert "investigation_input_types = local.investigation ? [" in ava_tf
def test_the_result_tool_takes_the_patient_and_conversation_from_the_flow_and_only_the_task_id_from_the_model():
    ava_tf = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
    block = ava_tf.split("investigation_shapes = merge({}, [for _ in local.investigation_on : {", 1)[1].split("}]...)", 1)[0]
    assert 'patient_ref     = { type = "PatientRef", source = "External" }' in block
    assert 'conversation_id = { type = "ConversationId", source = "External" }' in block
    assert 'task_id         = { type = "TaskId", source = "ToolInput" }' in block
    assert block.count("ToolInput") == 1
def test_the_response_type_declares_module_4s_version_2_fields():
    # The list is checked against module 04's schema by scripts/tests/test_investigation_contract_sync.py (a module can't read another's files).
    ava_tf = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
    line = next(l for l in ava_tf.splitlines() if "InvestigationCheckResult = {" in l)
    assert set(re.findall(r"(\w+) = \"", line.split("{", 1)[1])) == {
        "version", "status", "determination", "reason_code", "message", "message_id", "task_id", "case_offer", "needs_person"}
# ---- context from the front door: IDs only, supplied by the flow, never typed by the patient
def test_bot_flow_accepts_the_intent_and_procedure_id_and_passes_them_to_the_ava():
    flow = (MODULE / "flows" / "self-service-bot-flow.yaml.tftpl").read_text(encoding="utf-8")
    for name in ("Flow.intent", "Flow.procedure_id"):
        assert re.search(rf"name: {re.escape(name)}\n\s+isInput: true", flow)          # an input of the flow
    assert "intent_id:\n                        exp: Flow.intent" in flow
    assert "procedure_id:\n                        exp: Flow.procedure_id" in flow
    assert "Message" not in flow                                                       # no patient text reaches the AVA from here
def test_start_context_carries_only_the_two_ids_and_no_tool_takes_them():
    ava_tf = (MODULE / "infra" / "ava.tf").read_text(encoding="utf-8")
    block = ava_tf.split("start_context = {", 1)[1].split("\n  }\n", 1)[0]
    assert re.findall(r"^\s+(\w+)\s+= \{ type", block, re.M) == ["intent_id", "procedure_id"]
    assert 'for_each = local.start_context' in ava_tf
    # The tools still take only patient_ref and conversation_id from the flow; the new IDs are context, not tool inputs.
    assert "source = \"External\" }" in ava_tf and "intent" not in ava_tf.split("tool_shapes = {", 1)[1].split("# With module 04 deployed", 1)[0]
