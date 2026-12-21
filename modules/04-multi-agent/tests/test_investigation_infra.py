"""Who may do what, read from the Terraform text (spec 04-evidence-investigation, tasks 5.1 to 5.3).
Terraform isn't applied anywhere (plan only), so these tests read infra/*.tf and hold the line on the permissions that matter:
the investigator can't write what it reads, only the right functions can wake an execution or call the specialist, nothing can write
to the EHR, and every new resource is behind the flag. They don't show the deployment works; `terraform validate` and Checkov cover
syntax and wildcard policies, and nothing here has run against AWS.
"""
from __future__ import annotations
import re
from pathlib import Path
import pytest
INFRA = Path(__file__).resolve().parents[1] / "infra"
def text(name: str) -> str:
    return (INFRA / name).read_text(encoding="utf-8")
def block(source: str, header: str) -> str:
    """The body of the first `header { ... }` block, found by matching braces."""
    start = source.index(header)
    depth, i = 0, source.index("{", start)
    for j in range(i, len(source)):
        depth += {"{": 1, "}": -1}.get(source[j], 0)
        if depth == 0:
            return source[i : j + 1]
    raise AssertionError("unbalanced braces")
def actions(body: str) -> set[str]:
    found = set()
    for m in re.finditer(r"actions\s*=\s*(?:concat\()?\[?([^\]\)]*)", body):
        found |= set(re.findall(r'"([a-z0-9-]+:[A-Za-z*]+)"', m.group(1)))
    if "local.table_read" in body:
        found |= {"dynamodb:GetItem", "dynamodb:Query"}
    if "local.table_write" in body:
        found |= {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:ConditionCheckItem"}
    return found
IAM = text("investigation_iam.tf")
def policy(name: str) -> str:
    return block(IAM, f'data "aws_iam_policy_document" "{name}"')
WRITES = {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:ConditionCheckItem", "dynamodb:TransactWriteItems", "dynamodb:BatchWriteItem"}
# ------------------------------------------------------------------ the investigator
def test_the_investigator_cannot_write_tasks_reviews_the_index_or_documents():
    body = policy("investigator")
    assert not (actions(body) & WRITES), actions(body) & WRITES
    assert "dynamodb:Scan" not in body
    # S3 writes go to its own packet and trace only.
    for statement in re.findall(r'statement \{(.*?)\n  \}', body, re.S):
        if "s3:PutObject" in statement:
            assert "inv_s3.packets" in statement and "inv_s3.traces" in statement
            for forbidden in ("inv_s3.documents", "inv_s3.records", "inv_s3.quarantine", "inv_s3.config"):
                assert forbidden not in statement
def test_the_investigator_cannot_reach_the_specialist_the_ehr_or_the_state_machine():
    body = policy("investigator")
    for forbidden in ("InvokeAgentRuntime", "lambda:InvokeFunction", "states:", "sqs:", "secretsmanager:", "ehr_"):
        assert forbidden not in body, forbidden
def test_the_investigators_model_calls_need_the_guardrail():
    body = policy("investigator")
    assert "bedrock:GuardrailIdentifier" in body and "bedrock:ApplyGuardrail" in body
# ------------------------------------------------------------------ who may wake, ask, or call what
def test_only_wait_and_review_can_wake_an_execution():
    holders = {n for n in ("advance", "resume", "wait", "expire", "review", "investigator", "bridge_investigation", "workflow")
               if "states:SendTaskSuccess" in policy(f"investigation_{n}" if n in ("advance", "resume", "wait", "expire", "review") else n)}
    assert holders == {"wait", "review"}
def test_only_the_bridge_can_start_an_execution():
    holders = [n for n in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM) if "states:StartExecution" in policy(n)]
    assert holders == ["bridge_investigation"]
def test_only_resume_can_ask_the_specialist_and_only_advance_can_start_the_investigator():
    ask = [n for n in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM) if "agent_runtime.agent.agent_runtime_arn" in policy(n)]
    start = [n for n in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM) if "agent_runtime.investigator[0]" in policy(n)]
    assert ask == ["investigation_resume"] and start == ["investigation_advance"]
def test_no_new_role_can_write_to_the_ehr():
    assert "ehr_write_function" not in IAM
    for name in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM):
        body = policy(name)
        if "lambda:InvokeFunction" in body:
            assert ("local.ehr_read_function_arn" in body or "investigation[k].arn" in body or 'investigation["connector"].arn' in body
                    or (name == "bridge_investigation" and 'resources = [aws_lambda_function.investigation["handoff"].arn]' in body)), name
def test_wait_and_expire_cannot_read_documents_or_call_a_model():
    for name in ("investigation_wait", "investigation_expire"):
        body = policy(name)
        for forbidden in ("s3:", "bedrock", "InvokeAgentRuntime"):
            assert forbidden not in body, (name, forbidden)
def test_only_advance_uses_a_model_among_the_functions():
    holders = [n for n in ("advance", "resume", "wait", "expire", "review") if "bedrock:InvokeModel" in policy(f"investigation_{n}")]
    assert holders == ["advance"]
def test_review_is_the_only_function_that_scans_the_table():
    holders = [n for n in ("advance", "resume", "wait", "expire", "review") if "dynamodb:Scan" in policy(f"investigation_{n}")]
    assert holders == ["review"]
# ------------------------------------------------------------------ every role is scoped to this module's own things
def test_no_policy_names_a_wildcard_action_or_a_resource_star_beyond_the_documented_ones():
    allowed_star = {"Tracing", "WakeAnExecutionThatAlreadyHasADecision", "WakeThePausedExecution", "DeliverLogs"}
    for name in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM):
        for statement in re.findall(r"statement \{(.*?)\n  \}", policy(name), re.S):
            sid = re.search(r'sid\s*=\s*"([^"]+)"', statement)
            for action in re.findall(r'"([a-z0-9-]+:[A-Za-z*]+)"', statement):
                assert "*" not in action, (name, action)
            if re.search(r'resources\s*=\s*\["\*"\]', statement):
                assert sid and sid.group(1) in allowed_star, (name, sid and sid.group(1))
def test_every_function_has_its_own_role_and_log_group():
    infra = text("investigation.tf")
    assert 'aws_iam_role" "investigation"' in IAM and 'for_each           = local.inv ? local.inv_functions : {}' in IAM
    assert "aws_iam_role.investigation[each.key].arn" in infra and "aws_cloudwatch_log_group.investigation[each.key]" in IAM
    assert set(re.findall(r'^\s+(advance|wait|resume|expire|chatend|review)\s+=\s+\{ handler', infra, re.M)) == {"advance", "wait", "resume", "expire", "chatend", "review"}
# ------------------------------------------------------------------ everything is behind the flag
def test_every_new_resource_is_off_unless_the_investigation_is_on():
    for name in ("investigation.tf", "investigation_iam.tf", "investigation_workflow.tf", "investigation_runtime.tf", "investigation_ops.tf", "investigation_escalation.tf"):
        source = text(name)
        for m in re.finditer(r'^(resource|data) "([a-z0-9_]+)" "([a-z0-9_]+)" \{\n(.*?)\n\}\n', source, re.M | re.S):
            kind, rtype, rname, body = m.groups()
            gated = re.search(r"^\s+(count|for_each)\s+=", body, re.M)
            # A policy document that points at no resource (a trust policy) creates nothing, so it needs no gate.
            inert = kind == "data" and rtype == "aws_iam_policy_document" and ("aws_" not in body.replace("aws_account", "").replace("aws:", "") or "source_policy_documents" in body)
            assert gated or inert, f"{name}: {rtype}.{rname} isn't gated"
            if gated:
                line = re.search(r"^\s+(?:count|for_each)\s+=.*$", body, re.M).group(0)
                assert re.search(r"local\.inv|local\.red_team|investigation_enabled|local\.investigation_policies|local\.review_routes|local\.live_connectors|local\.investigation_log_metrics", line), f"{name}: {rtype}.{rname}: {line.strip()}"
def test_enabling_needs_a_genesys_region_and_the_investigator_package_but_no_named_reviewer():
    main = text("main.tf")
    assert "!var.investigation_enabled || var.genesys_region != null" in main
    assert "investigation_reviewer_user_id" not in main
    assert "nobody can decide" not in text("variables.tf") and "preferred agent" in text("variables.tf")
    assert "fileexists(local.investigator_zip)" in main
def test_state_machine_history_has_no_payload_and_failures_drop_their_cause():
    flow = text("investigation_workflow.tf")
    assert "include_execution_data = false" in flow
    catches = re.findall(r"\{ ErrorEquals[^}]*\}", flow)
    assert len(catches) == 5 and all("ResultPath = null" in c for c in catches), catches
    assert 'CUSTOMER_MANAGED_KMS_KEY' in flow
def test_the_review_api_has_a_throttle_and_logs_no_bodies_or_headers():
    api = text("investigation.tf")
    assert "throttling_rate_limit" in api.split('"aws_apigatewayv2_stage" "reviews"', 1)[1]
    log_format = api.split('"aws_apigatewayv2_stage" "reviews"', 1)[1].split("jsonencode(", 1)[1].split(")", 1)[0]
    for forbidden in ("request.header", "requestBody", "authorization", "Authorization", "request.querystring"):
        assert forbidden not in log_format
def test_protected_data_expires_and_documents_do_not():
    infra = text("investigation.tf")
    assert '["packets", "records", "traces", "quarantine"]' in infra and "investigation_protected_retention_days" in infra
def test_data_stores_use_the_modules_key():
    infra = text("investigation.tf")
    assert "kms_key_arn = aws_kms_key.agent.arn" in block(infra, 'resource "aws_dynamodb_table" "investigation"')
    assert "aws_kms_key.agent.arn" in block(infra, 'resource "aws_s3_bucket_server_side_encryption_configuration" "investigation"')
    assert "aws_kms_key.agent.arn" in block(infra, 'resource "aws_sqs_queue" "investigation_dlq"')
def test_the_live_connector_target_is_off_and_scoped_by_one_header():
    ops = text("investigation_ops.tf")
    assert "live_connectors = local.inv && var.investigation_live_connectors_enabled" in ops
    assert "THE GATEWAY DOES NOT CARRY THE PATIENT SCOPE" in ops
    target = block(ops, 'resource "aws_bedrockagentcore_gateway_target" "documents"')
    assert 'allowed_request_headers = ["x-careconnect-task"]' in target                      # one header, nothing else forwarded
    assert "allowed_response_headers" not in target and "allowed_query_parameters" not in target
    assert 'aws_lambda_function.investigation["connector"].arn' in target
    assert 'authorizer_type = "AWS_IAM"' in block(ops, 'resource "aws_bedrockagentcore_gateway" "investigation"')
def test_the_connector_writes_nothing():
    body = policy("investigation_connector")
    assert not (actions(body) & WRITES) and "s3:PutObject" not in body and "s3:DeleteObject" not in body
    for forbidden in ("bedrock:InvokeModel", "InvokeAgentRuntime", "states:", "sqs:", "lambda:"):
        assert forbidden not in body, forbidden
    # It screens each passage with the evidence guardrail (a blocked one is withheld), and calls no model.
    assert '"bedrock:ApplyGuardrail"' in body and "local.evidence_guardrail_arn" in body
def test_with_live_connectors_the_investigator_reaches_documents_only_through_the_gateway():
    body = policy("investigator")
    gateway = body.split('sid       = "CallTheDocumentGatewayOnly"')[0].rsplit("dynamic", 1)[1]
    assert "local.live_connectors ? [1] : []" in gateway
    part = body.split('sid       = "ReadDocuments"')[0].rsplit("dynamic", 1)[1]
    assert "local.live_connectors ? [] : [1]" in part                                          # direct document reads only without the gateway
    table = body.split('sid       = "ReadTheTaskAndTheIndexOnly"')[1].split("\n  }", 1)[0]
    assert '"TASK#*"' in table and "dynamodb:LeadingKeys" in table                             # task items only, when live
    assert "bedrock-agentcore:InvokeGateway" in body and "gateway_arn" in body
def test_only_the_gateway_can_invoke_the_connector():
    ops = text("investigation_ops.tf")
    holders = [n for n in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM + ops)
               if 'investigation["connector"].arn' in block(IAM + ops, f'data "aws_iam_policy_document" "{n}"')]
    assert holders == ["gateway"]

def test_every_role_that_reads_the_bucket_can_list_it_so_a_missing_object_is_not_found():
    """Found on the first sandbox run: S3 answers a read of a missing object with 403 unless the caller may list the bucket, and a
    prefix condition doesn't apply to that check. Packets, traces and result records are read before they exist."""
    readers = []
    for name in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM):
        body = policy(name)
        if "s3:GetObject" in body and "inv_s3." in body.replace("inv_s3.config", ""):
            readers.append(name)
            listing = [s for s in re.findall(r"statement \{(.*?)\n  \}", body, re.S) if "s3:ListBucket" in s]
            assert listing, f"{name} reads the bucket but can't list it"
            assert all("local.inv_s3.bucket" in s and "s3:prefix" not in s and "dynamic" not in s for s in listing), name
    assert set(readers) >= {"investigation_advance", "investigation_resume", "investigation_review", "investigator", "bridge_investigation"}

def test_the_investigations_model_calls_use_the_evidence_guardrail_and_the_specialist_keeps_the_phi_one():
    """Module 12's evidence guardrail leaves out the topic that blocked clinical notes; nothing patient-facing may use it."""
    for name in ("investigation_advance", "investigation_redteam", "investigator"):
        body = policy(name)
        assert "local.inv_s3.guardrail_version_arn" in body and "local.evidence_guardrail_arn" in body, name
        assert "local.guardrail_arn" not in body, name
    assert 'guardrail_version_arn = "${local.evidence_guardrail_arn}:${local.evidence_guardrail_version}"' in IAM
    agent = text("agentcore.tf")
    assert '"${local.guardrail_arn}:${local.guardrail_version}"' in agent and "evidence" not in agent
    assert "merge(local.evidence_governed_env, {" in text("investigation.tf") and "merge(local.evidence_governed_env, {" in text("investigation_runtime.tf")
    assert "CARECONNECT_GUARDRAIL_ID      = local.evidence_guardrail_id" in text("main.tf")
def test_only_the_investigations_own_roles_name_the_evidence_guardrail():
    for name in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM):
        body = policy(name)
        if "evidence_guardrail" in body or "guardrail_version_arn" in body:
            assert name in ("investigation_advance", "investigation_redteam", "investigator", "investigation_connector"), name

def test_the_investigation_has_its_own_model_setting_and_the_specialist_keeps_ai_model_id():
    main = text("main.tf")
    assert "investigation_model_id         = coalesce(var.investigation_model_id, local.ai_model_id)" in main
    assert "CARECONNECT_AI_MODEL_ID       = local.investigation_call_model_id" in main       # in evidence_governed_env only: the profile when the investigation is on
    assert "investigation_call_model_id = var.investigation_enabled ? aws_bedrock_inference_profile.investigation[0].arn : local.investigation_model_id" in main
    for name in ("investigation_advance", "investigation_redteam", "investigator"):
        assert "local.investigation_model_arns" in policy(name) and "local.model_arns" not in policy(name), name
    agent = text("agentcore.tf")
    assert "resources = local.model_arns" in agent and "investigation_model" not in agent
    assert "merge(local.governed_env, {" in agent or "local.governed_env" in agent            # the specialist's environment is unchanged

def test_only_advance_resume_expire_chatend_and_handoff_read_the_genesys_service_credential():
    """The recheck (resume) asks Genesys Cloud for the reviewer's roles; the same credential opens (advance, chatend) and closes (resume, expire) the
    workitem of a review, and moves a needs_person chat to the queue (handoff). Nothing else needs it, and the review API resolves each caller's own
    token. The bridge never reads it: it invokes the handoff function."""
    holders = [n for n in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM) if "local.genesys_secret_arn" in policy(n)]
    assert holders == ["investigation_advance", "investigation_resume", "investigation_expire", "investigation_chatend", "investigation_handoff"]
    for name in holders:
        body = policy(name)
        assert "secretsmanager:GetSecretValue" in body and "local.governance_kms_key_arn" in body and '"secretsmanager.${local.region}.amazonaws.com"' in body
    assert "GENESYS_SECRET_ARN" in text("investigation.tf") and "= local.genesys_secret_arn" in text("investigation.tf")
def test_only_the_functions_that_open_a_workitem_read_module_01s_queue_ids_and_only_that_one_parameter():
    holders = [n for n in re.findall(r'data "aws_iam_policy_document" "([a-z_]+)"', IAM) if "ssm:" in policy(n)]
    assert holders == ["investigation_advance", "investigation_chatend", "investigation_handoff"]     # handoff: the review queue's ID
    for name in holders:
        assert re.findall(r'"(ssm:[A-Za-z*]+)"', policy(name)) == ["ssm:GetParameter"]
        assert "resources = [local.queue_ids_parameter_arn]" in policy(name)
    escalation = text("investigation_escalation.tf")
    assert "/01-front-door/queue_ids" in escalation and "parameter${local.queue_ids_parameter_name}" in escalation
def test_the_workbin_and_worktype_exist_only_with_the_investigation():
    escalation = text("investigation_escalation.tf")
    for kind in ("genesyscloud_task_management_workbin", "genesyscloud_task_management_worktype", "genesyscloud_auth_division_home"):
        assert re.search(rf'(resource|data) "{kind}" "[a-z]+" {{\n  count\s+= local.inv \? 1 : 0', escalation), kind
    worktype = block(escalation, 'resource "genesyscloud_task_management_worktype" "escalation"')
    assert "assignment_enabled = local.escalation_queue_id != null" in worktype and "default_queue_id   = local.escalation_queue_id" in worktype
    assert "ESCALATION_QUEUE_KEY" in escalation and "var.investigation_scenario.escalation.queue" in escalation
    for name in ("ESCALATION_WORKBIN_ID", "ESCALATION_WORKTYPE_ID", "ESCALATION_QUEUE_IDS_PARAMETER"):
        assert name in escalation
    assert "local.escalation_env" in text("investigation.tf")
def test_the_queue_id_is_never_a_terraform_variable():
    assert "queue_id" not in text("variables.tf").replace("queue_ids", "")
def test_the_worktype_routes_only_when_module_01_published_the_packs_queue():
    # Genesys Cloud refuses assignment without a default queue (sandbox, December 2026): both follow the published queue.
    tf = text("investigation_escalation.tf")
    assert 'data "aws_ssm_parameters_by_path" "front_door"' in tf
    assert "assignment_enabled = local.escalation_queue_id != null" in tf
    assert "default_queue_id   = local.escalation_queue_id" in tf
    assert "lookup(local.escalation_queue_ids, try(var.investigation_scenario.escalation.queue" in tf
def test_the_response_contract_for_both_data_actions_includes_needs_person():
    assert "investigation_response.schema.json" in text("genesys.tf")
    import json
    contract = json.loads((INFRA.parent / "schemas" / "investigation_response.schema.json").read_text(encoding="utf-8"))
    assert "needs_person" in contract["properties"] and "needs_person" in contract["required"]
def test_the_bridge_has_the_memory_that_keeps_its_first_call_after_idle_fast():
    # A Lambda's CPU follows its memory. At 256 MB the first call after idle took about 5 s; at 1769 MB (one vCPU) about 1.5 s client-observed.
    body = block(text("bridge.tf"), 'resource "aws_lambda_function" "bridge"')
    assert int(re.search(r"memory_size\s*=\s*(\d+)", body).group(1)) >= 1024
# ------------------------------------------------------------------ the optional budget
BUDGET = text("investigation_budget.tf")
def test_the_budget_exists_only_with_the_investigation_a_limit_and_an_email_and_defaults_to_none():
    assert re.search(r"investigation_budget\s*=\s*local\.inv && var\.investigation_monthly_budget_usd != null && var\.investigation_budget_alert_email != null", BUDGET)
    assert re.search(r'resource "aws_budgets_budget" "investigation" \{\s*count\s*=\s*local\.investigation_budget \? 1 : 0', BUDGET)
    variables = text("variables.tf")
    for name in ("investigation_monthly_budget_usd", "investigation_budget_alert_email"):
        assert re.search(rf'variable "{name}" \{{[^}}]*?default\s*=\s*null', variables, re.S), name
def test_the_budget_is_filtered_to_the_modules_cost_allocation_tag_and_alerts_at_80_and_100():
    assert 'format("user:careconnect:module$%s", local.module)' in BUDGET and 'name   = "TagKeyValue"' in BUDGET
    thresholds = re.findall(r"threshold\s*=\s*(\d+)", BUDGET)
    assert thresholds == ["80", "100"] and BUDGET.count("subscriber_email_addresses = [var.investigation_budget_alert_email]") == 2
    assert 'limit_unit   = "USD"' in BUDGET and 'time_unit    = "MONTHLY"' in BUDGET
def test_the_budget_is_tagged_and_adds_no_iam_or_secrets():
    assert '"project"            = "careconnect"' in BUDGET and '"careconnect:module" = local.module' in BUDGET
    assert "aws_iam" not in BUDGET and "secret" not in BUDGET.lower()
# ------------------------------------------------------------------ the optional warm-up ping
WARMUP = text("investigation_warmup.tf")
def test_the_warm_up_exists_only_with_the_investigation_and_a_number_of_minutes_and_defaults_to_none():
    assert "bridge_warmup = local.inv && var.investigation_bridge_warmup_minutes != null" in WARMUP
    assert len(re.findall(r"count\s*=\s*local\.bridge_warmup \? 1 : 0", WARMUP)) == len(re.findall(r'^resource |^data ', WARMUP, re.M))
    assert re.search(r'variable "investigation_bridge_warmup_minutes" \{[^}]*?default\s*=\s*null', text("variables.tf"), re.S)
def test_the_warm_up_role_may_only_invoke_the_bridge_and_only_for_this_account():
    body = block(WARMUP, 'data "aws_iam_policy_document" "bridge_warmup"')
    assert actions(body) == {"lambda:InvokeFunction"} and "resources = [aws_lambda_function.bridge.arn]" in body and '"*"' not in body
    trust = block(WARMUP, 'data "aws_iam_policy_document" "bridge_warmup_trust"')
    assert "scheduler.amazonaws.com" in trust and "aws:SourceAccount" in trust
def test_the_warm_up_sends_the_one_event_the_bridge_recognises_once_and_without_retries():
    schedule = block(WARMUP, 'resource "aws_scheduler_schedule" "bridge_warmup"')
    assert "input    = jsonencode({ careconnect_warmup = true })" in schedule and "maximum_retry_attempts = 0" in schedule
    assert 'mode = "OFF"' in schedule and "arn      = aws_lambda_function.bridge.arn" in schedule
    assert "rate(1 minute)" in schedule and "rate(${var.investigation_bridge_warmup_minutes} minutes)" in schedule
def test_the_warm_up_is_tagged_through_its_group_and_adds_no_secret_or_data_access():
    assert 'resource "aws_scheduler_schedule_group" "bridge_warmup"' in WARMUP and "group_name  = aws_scheduler_schedule_group.bridge_warmup[0].name" in WARMUP
    code = "\n".join(line for line in WARMUP.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"secret|dynamodb|s3:|bedrock|kms", code, re.I)
