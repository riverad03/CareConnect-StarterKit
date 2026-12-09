"""The state machine, workflow and trigger definitions, and story separation (requirements 1-5, eval E3)."""

from __future__ import annotations

import re
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
STEPS_TF = (MODULE / "infra" / "stepfunctions.tf").read_text(encoding="utf-8")
WORKFLOW_TF = (MODULE / "infra" / "workflow.tf").read_text(encoding="utf-8")
TEMPLATE = (MODULE / "flows" / "triage-workflow.yaml.tftpl").read_text(encoding="utf-8")
STORY_WORDS = ["chest pain", "nurse line", "careconnect health", "emergency", "urgent", "routine", "fever",
               "symptom_report", "red flag heard"]


def state_block(name: str) -> str:
    match = re.search(rf"^      {name} = (merge\(local\.task\.\w+, )?\{{\n(.*?)^      \}}\)?$", STEPS_TF, re.M | re.S)
    assert match, f"state {name} not found"
    return match.group(2)


def nexts(name: str) -> set[str]:
    return set(re.findall(r'Next\s*=\s*"(\w+)"', state_block(name)))


def has(pattern: str, text: str) -> bool:
    """A Terraform assignment, whatever `terraform fmt` does to the spacing."""
    return re.search(pattern.replace(" = ", r"\s*=\s*"), text) is not None


def test_every_step_before_publish_ends_in_publish_on_failure():
    assert nexts("Gather") == {"FailSafe", "Decide"}
    assert nexts("Decide") == {"FailSafe", "Summarize"}
    assert nexts("Summarize") == {"NoSummary", "Record"}
    assert nexts("FailSafe") == nexts("NoSummary") == {"Record"}
    assert nexts("Record") == {"Publish"}          # even when the record can't be written


def test_fail_safe_uses_the_highest_level_and_says_triage_was_unavailable():
    block = state_block("FailSafe")
    assert has(r"level = local\.highest", block) and has(r'status = "triage_unavailable"', block)


def test_state_machine_is_express_and_logs_no_execution_data():
    assert has(r'type = "EXPRESS"', STEPS_TF)
    assert has(r"include_execution_data = false", STEPS_TF) and has(r'level = "ERROR"', STEPS_TF)


def test_trigger_starts_the_workflow_for_the_nurse_queue_only():
    assert has(r'topic_name = "v2\.detail\.events\.conversation\.\{id\}\.acd\.start"', WORKFLOW_TF)
    assert has(r'jsonPath = "queueId"', WORKFLOW_TF) and has(r"value = local\.nurse_queue_id", WORKFLOW_TF)
    assert has(r'type = "Workflow"', WORKFLOW_TF)


def test_workflow_sends_only_the_conversation_id_and_always_ends():
    inputs = re.findall(r"^                      inputs:\n((?:                        .*\n)+)", TEMPLATE, re.M)
    assert inputs and re.findall(r"^                        (\w+):", inputs[0], re.M) == ["conversation_id"]
    after_call = TEMPLATE.split("              outputs:", 1)[1]
    assert after_call.count("endWorkflow:") == 3     # failure, timeout, then success
    assert "errorHandling:\n      endWorkflow:" in TEMPLATE


def test_no_story_wording_in_module_code():
    for folder in ("infra", "flows", "src"):
        for path in (MODULE / folder).rglob("*"):
            if path.suffix not in (".tf", ".tftpl", ".py") or ".terraform" in path.parts or ".build" in path.parts:
                continue
            quoted = " ".join(re.findall(r'"([^"\n]*)"', path.read_text(encoding="utf-8").lower()))
            for word in STORY_WORDS:
                assert word not in quoted, f"{path.relative_to(MODULE)} has story wording '{word}' in a string"
