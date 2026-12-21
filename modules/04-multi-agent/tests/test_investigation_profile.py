"""The investigation's application inference profile and dashboard, read from the Terraform text (no AWS).
Both exist only when the investigation is on; the profile carries the two cost tags; only the investigator's and the verifier's calls use
it (the patient-facing explanation keeps ai_model_id); and the dashboard reads counts, states and durations, never text."""
from __future__ import annotations
import re
from pathlib import Path
INFRA = Path(__file__).resolve().parents[1] / "infra"
def text(name: str) -> str:
    return (INFRA / name).read_text(encoding="utf-8")
PROFILE, DASH, MAIN = text("investigation_profile.tf"), text("investigation_dashboard.tf"), text("main.tf")
def test_the_profile_exists_only_with_the_investigation_and_carries_both_cost_tags():
    assert re.search(r'resource "aws_bedrock_inference_profile" "investigation" \{\s*count\s*=\s*local\.inv \? 1 : 0', PROFILE)
    assert '"careconnect:module"  = local.module' in PROFILE and '"careconnect:purpose" = "investigation"' in PROFILE
    assert "copy_from = local.investigation_profile_source" in PROFILE
def test_the_profile_is_used_for_the_investigators_calls_only():
    assert "CARECONNECT_AI_MODEL_ID       = local.investigation_call_model_id" in MAIN        # evidence_governed_env
    governed = MAIN[MAIN.index("governed_env = {"):MAIN.index("# The investigator's and the verifier's calls")]
    assert "CARECONNECT_AI_MODEL_ID        = local.ai_model_id" in governed                   # everything patient-facing is unchanged
    assert "local.investigation_call_model_id" not in governed
def test_the_role_may_call_the_profile_and_the_model_it_copies_and_nothing_wider():
    arns = MAIN[MAIN.index("investigation_model_arns    ="):].split("\n")[0]
    assert "aws_bedrock_inference_profile.investigation[0].arn" in arns and "local.investigation_underlying_arns" in arns and '"*"' not in arns
def test_the_dashboard_exists_only_with_the_investigation_and_shows_no_text():
    assert re.search(r'resource "aws_cloudwatch_dashboard" "investigation" \{\s*count\s*=\s*local\.inv \? 1 : 0', DASH)
    for wanted in ("investigation_move", "investigation_loop", "model_turns", "tokens", "duration_ms", "ApproximateNumberOfMessagesVisible", "REVIEW_PENDING"):
        assert wanted in DASH, wanted
    for forbidden in ("quote", "passage_text", "interpretation", "patient_ref", "subject_key"):
        assert forbidden not in DASH, forbidden
def test_the_token_widget_uses_the_profile_id_not_the_arn():
    # AWS/Bedrock publishes an application inference profile's metrics under its ID (the ARN's last part).
    widget = DASH[DASH.index("Investigation model tokens"):]
    line = [l for l in widget.splitlines() if "InputTokenCount" in l][0]
    assert 'element(split("/", aws_bedrock_inference_profile.investigation[0].arn), 1)' in line
    assert '"ModelId", aws_bedrock_inference_profile.investigation[0].arn' not in line
