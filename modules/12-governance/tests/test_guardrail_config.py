"""The PHI guardrail's Terraform masks both directions and holds no story wording (requirements 7.2-7.4).

Sandbox finding (28 Oct 2026): with only `action` set, Converse masks the
model's reply but sends the real values to the model. Each sensitive
information entry must also set input_action/input_enabled and
output_action/output_enabled. This test reads infra/bedrock.tf and fails if
any entry misses a direction.
"""

from __future__ import annotations

import re
from pathlib import Path

INFRA = Path(__file__).resolve().parents[1] / "infra"
BEDROCK_TF = (INFRA / "bedrock.tf").read_text(encoding="utf-8")

REQUIRED = {
    "action": '"ANONYMIZE"', "input_action": '"ANONYMIZE"', "output_action": '"ANONYMIZE"',
    "input_enabled": "true", "output_enabled": "true",
}
STORY_WORDS = ["diagnos", "patient record", "other patient", "refill", "careconnect health", "care team"]


def content_block(kind: str) -> str:
    """The `content { ... }` body of the dynamic block named `kind`."""
    match = re.search(rf'dynamic\s+"{kind}"\s*\{{.*?content\s*\{{(.*?)\n\s*\}}\n\s*\}}', BEDROCK_TF, re.S)
    assert match, f"dynamic {kind} block not found"
    return match.group(1)


def settings(block: str) -> dict[str, str]:
    return dict(re.findall(r"^\s*([a-z_]+)\s*=\s*(\S+)", block, re.M))


def test_pii_entities_mask_input_and_output():
    found = settings(content_block("pii_entities_config"))
    for key, value in REQUIRED.items():
        assert found.get(key) == value, f"pii_entities_config: {key} must be {value}"


def test_regexes_mask_input_and_output():
    found = settings(content_block("regexes_config"))
    for key, value in REQUIRED.items():
        assert found.get(key) == value, f"regexes_config: {key} must be {value}"


def test_prompt_attack_blocked_on_input():
    assert re.search(r'type\s*=\s*"PROMPT_ATTACK"\s*\n\s*input_strength\s*=\s*"HIGH"', BEDROCK_TF)


def test_denied_topics_and_messages_come_from_variables():
    assert "var.governed_ai.denied_topics" in BEDROCK_TF
    assert "var.governed_ai.blocked_input_message" in BEDROCK_TF
    assert "var.governed_ai.blocked_output_message" in BEDROCK_TF
    assert 'type       = "DENY"' in BEDROCK_TF


def test_no_story_wording_in_terraform():
    for path in INFRA.glob("*.tf"):
        text = path.read_text(encoding="utf-8").lower()
        for word in STORY_WORDS:
            assert word not in text, f"{path.name} contains story wording '{word}' (it belongs in the scenario pack)"


EVAL_TF = (INFRA / "eval-guardrail.tf").read_text(encoding="utf-8")


def test_eval_guardrail_masks_both_directions_and_has_no_topics():
    for kind in ("pii_entities_config", "regexes_config"):
        match = re.search(rf'dynamic\s+"{kind}"\s*\{{.*?content\s*\{{(.*?)\n\s*\}}\n\s*\}}', EVAL_TF, re.S)
        assert match, f"eval guardrail: {kind} missing"
        found = settings(match.group(1))
        for key, value in REQUIRED.items():
            assert found.get(key) == value, f"eval guardrail {kind}: {key} must be {value}"
    code = "\n".join(line for line in EVAL_TF.splitlines() if not line.lstrip().startswith("#"))
    assert "topic_policy_config" not in code and "content_policy_config" not in code


def test_no_module_role_may_use_the_eval_guardrail():
    for tf in (INFRA.parents[1]).glob("*/infra/*.tf"):
        if tf.parent == INFRA:
            continue
        assert "eval_guardrail" not in tf.read_text(encoding="utf-8"), f"{tf} references the eval-judge guardrail"


def test_callers_get_a_published_version_that_outlives_updates():
    assert 'resource "aws_bedrock_guardrail_version" "phi"' in BEDROCK_TF
    # Old versions stay, so AI modules not yet re-applied keep working after a guardrail change.
    block = BEDROCK_TF.split('resource "aws_bedrock_guardrail_version" "phi"', 1)[1].split("\nresource ", 1)[0]
    assert re.search(r"skip_destroy\s*=\s*true", block)
    ssm = (INFRA / "ssm.tf").read_text(encoding="utf-8")
    assert "guardrail_version      = local.phi_guardrail_version" in ssm


def test_republish_adds_a_version_and_keeps_the_first():
    """governance.guardrail_republish: a new version from the same configuration, as a create, never a replace
    of the first version; callers (SSM and the output) get the newest one."""
    block = BEDROCK_TF.split('resource "aws_bedrock_guardrail_version" "phi_republished"', 1)[1].split("\nlocals ", 1)[0]
    assert re.search(r"count\s*=\s*var\.governance_guardrail_republish > 0 \? 1 : 0", block)
    assert re.search(r"skip_destroy\s*=\s*true", block)
    assert "var.governance_guardrail_republish}" in block            # a raise publishes again
    assert "replace_triggered_by = [terraform_data.guardrail_config]" in block
    first = BEDROCK_TF.split('resource "aws_bedrock_guardrail_version" "phi"', 1)[1].split("\nresource ", 1)[0]
    assert "republish" not in first                                  # the first version's plan doesn't change
    assert re.search(r"phi_guardrail_version = \(var\.governance_guardrail_republish > 0\s*\n\s*\? "
                     r"aws_bedrock_guardrail_version\.phi_republished\[0\]\.version", BEDROCK_TF)
    outputs = (INFRA / "outputs.tf").read_text(encoding="utf-8")
    assert "value       = local.phi_guardrail_version" in outputs

EVIDENCE_TF = (INFRA / "evidence-guardrail.tf").read_text(encoding="utf-8")
def test_the_evidence_guardrail_masks_both_directions_and_blocks_prompt_attacks():
    for kind in ("pii_entities_config", "regexes_config"):
        match = re.search(rf'dynamic\s+"{kind}"\s*\{{.*?content\s*\{{(.*?)\n\s*\}}\n\s*\}}', EVIDENCE_TF, re.S)
        assert match, f"evidence guardrail: {kind} missing"
        found = settings(match.group(1))
        for key, value in REQUIRED.items():
            assert found.get(key) == value, f"evidence guardrail {kind}: {key} must be {value}"
    assert re.search(r'type\s*=\s*"PROMPT_ATTACK"\s*\n\s*input_strength\s*=\s*"HIGH"', EVIDENCE_TF)
    assert "for_each = toset(local.content_filters)" in EVIDENCE_TF
def test_the_evidence_guardrail_differs_from_the_phi_guardrail_only_in_its_topics():
    """Everything but the topic list is the same text as bedrock.tf, so the two can't drift apart."""
    def body(text, resource):
        start = text.index(f'resource "aws_bedrock_guardrail" "{resource}"')
        block = text[start:text.index("\n}\n", start)]
        block = block.split("sensitive_information_policy_config", 1)[1]
        block = block.replace("local.evidence_topics", "TOPICS").replace("var.governed_ai.denied_topics", "TOPICS")
        return "\n".join(line for line in block.splitlines() if line.strip())
    assert body(EVIDENCE_TF, "evidence") == body(BEDROCK_TF, "phi")
def test_the_evidence_guardrail_leaves_out_only_the_named_topics():
    assert "if !contains(var.governed_ai.evidence_excluded_topics, t.name)" in EVIDENCE_TF
    variables = (INFRA / "variables.tf").read_text(encoding="utf-8")
    assert "evidence_excluded_topics = optional(list(string), [])" in variables
    assert "may name only topics in governed_ai.denied_topics" in variables
