# ----------------------------------------------------------------- evidence investigation (optional, off by default)
#
# Spec: .kiro/specs/04-evidence-investigation. Everything in the investigation*.tf files is created only when
# investigation_enabled is true. With it false, none of these resources exists and the version 1 resources are unchanged.
# PLAN ONLY: written and validated, never applied. main.tf refuses investigation_enabled = true until the maintainers have applied
# it in a sandbox and removed that guard.
#
#   investigation.tf            this file: the stores, the scenario config, the Lambda package, the five functions, the review API
#   investigation_iam.tf        one least-privilege role per function, the investigator's role, the Step Functions role, the bridge's extra access
#   investigation_workflow.tf   the Step Functions Standard state machine (advance, wait for a person, resume, expire)
#   investigation_escalation.tf the workbin and worktype for the workitem an unknown result opens, and the settings the functions read
#   investigation_runtime.tf    the investigator's own AgentCore Runtime
#   investigation_ops.tf        alarms, and the optional AgentCore Gateway (MCP) target for live connectors (plan only)
locals {
  inv                       = var.investigation_enabled
  investigator_runtime_name = "careconnect_${replace(var.deployment_name, "-", "_")}_04_investigator"
  state_machine_name        = "${local.prefix}-investigation"
  state_machine_arn         = "arn:${local.partition}:states:${local.region}:${local.account_id}:stateMachine:${local.state_machine_name}"
  investigator_zip          = "${local.build}/investigator.zip"
  review_ttl_seconds        = var.investigation_scenario.review.ttl_hours * 3600
  # The scenario config the investigation reads: the same rules and wording as the agent's, plus the investigation block. A separate
  # object, so the version 1 agent's config (and its version) never changes. Its S3 version ID is the rules version of every task.
  investigation_config = jsonencode({
    procedures    = var.procedures
    rules         = var.rules
    default_rule  = var.default_rule
    reasons       = var.reasons
    agent         = var.agent
    ai_label      = local.ai_label
    investigation = var.investigation_scenario
  })
}
# ----------------------------------------------------------------- the stores
# One DynamoDB table: tasks, events, reviews, wait tokens and the passage index, told apart by key prefix (see the stores in
# src/investigation). On demand, so it costs nothing while idle. expires_at is the TTL.
resource "aws_dynamodb_table" "investigation" {
  #checkov:skip=CKV_AWS_28:Demo-only. Point-in-time recovery adds cost; the data is synthetic and rebuilt from the scenario pack.
  #checkov:skip=CKV2_AWS_16:Demo-only. On-demand capacity has nothing to autoscale.
  count        = local.inv ? 1 : 0
  name         = "${local.prefix}-investigation"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"
  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }
  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.agent.arn
  }
  point_in_time_recovery {
    enabled = false
  }
}
# Documents (immutable per version), protected packets, review records, traces and quarantined packets.
resource "aws_s3_bucket" "investigation" {
  #checkov:skip=CKV_AWS_18:Demo-only. Access logging would need a second bucket; the objects are synthetic.
  #checkov:skip=CKV_AWS_144:Demo-only. Cross-Region replication isn't needed for synthetic, rebuildable data.
  #checkov:skip=CKV2_AWS_62:Demo-only. Nothing reacts to object events.
  count         = local.inv ? 1 : 0
  bucket_prefix = "${local.prefix}-inv-"
  force_destroy = true # demo-only: teardown removes every version too
}
resource "aws_s3_bucket_versioning" "investigation" {
  count  = local.inv ? 1 : 0
  bucket = aws_s3_bucket.investigation[0].id
  versioning_configuration {
    status = "Enabled"
  }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "investigation" {
  count  = local.inv ? 1 : 0
  bucket = aws_s3_bucket.investigation[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.agent.arn
    }
    bucket_key_enabled = true
  }
}
resource "aws_s3_bucket_public_access_block" "investigation" {
  count                   = local.inv ? 1 : 0
  bucket                  = aws_s3_bucket.investigation[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_lifecycle_configuration" "investigation" {
  count  = local.inv ? 1 : 0
  bucket = aws_s3_bucket.investigation[0].id
  # Packets, review records, traces and quarantined packets hold quotations and rationale: they expire. Documents don't (teardown removes them).
  dynamic "rule" {
    for_each = toset(["packets", "records", "traces", "quarantine"])
    content {
      id     = "expire-${rule.value}"
      status = "Enabled"
      filter {
        prefix = "${rule.value}/"
      }
      expiration {
        days = var.investigation_protected_retention_days
      }
      noncurrent_version_expiration {
        noncurrent_days = 1
      }
    }
  }
  rule {
    id     = "expire-old-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 7
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
  depends_on = [aws_s3_bucket_versioning.investigation]
}
data "aws_iam_policy_document" "investigation_bucket" {
  count = local.inv ? 1 : 0
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.investigation[0].arn, "${aws_s3_bucket.investigation[0].arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}
resource "aws_s3_bucket_policy" "investigation" {
  count      = local.inv ? 1 : 0
  bucket     = aws_s3_bucket.investigation[0].id
  policy     = data.aws_iam_policy_document.investigation_bucket[0].json
  depends_on = [aws_s3_bucket_public_access_block.investigation]
}
# The scenario config lives in the agent bucket (already versioned, already this module's), under its own prefix.
resource "aws_s3_object" "investigation_config" {
  count        = local.inv ? 1 : 0
  bucket       = aws_s3_bucket.agent.id
  key          = "investigation/config.json"
  content      = local.investigation_config
  content_type = "application/json"
  kms_key_id   = aws_kms_key.agent.arn
  depends_on   = [aws_s3_bucket_versioning.agent, aws_s3_bucket_server_side_encryption_configuration.agent]
}
# What dies in the workflow goes here: task IDs, a state, a reason code, a count and an error class name. Never text.
resource "aws_sqs_queue" "investigation_dlq" {
  count                     = local.inv ? 1 : 0
  name                      = "${local.prefix}-investigation-dlq"
  kms_master_key_id         = aws_kms_key.agent.arn
  message_retention_seconds = 1209600 # 14 days, the maximum
}
# ----------------------------------------------------------------- the Lambda package
# Everything the five functions import: the investigation package, the bridge's A2A client (the specialist call reuses it), the
# policy rules (only the coordinator reads them), the vendored helpers and the schemas. tests/test_packaging.py checks that every
# import the handlers can reach is in these lists, and that the investigator's package has no rules and no bridge.
locals {
  investigation_source_globs = ["investigation/**/*.py", "bridge/**/*.py", "agent/__init__.py", "agent/rules.py", "workflow_handlers.py", "review_handler.py"]
  # What the bridge also needs for the version 2 route (it imports these lazily; empty when the investigation is off, so the
  # version 1 package is byte-for-byte what it was).
  bridge_investigation_globs = ["investigation/**/*.py", "agent/__init__.py", "agent/rules.py"]
  investigation_files = merge(
    { for f in setunion([for g in local.investigation_source_globs : fileset("${path.module}/../src", g)]...) : f => file("${path.module}/../src/${f}") },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => file("${path.module}/../lib/${f}") },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => file("${path.module}/../schemas/${f}") },
  )
}
data "archive_file" "investigation" {
  count       = local.inv ? 1 : 0
  type        = "zip"
  output_path = "${local.build}/investigation.zip"
  dynamic "source" {
    for_each = local.investigation_files
    content {
      filename = source.key
      content  = source.value
    }
  }
}
# ----------------------------------------------------------------- the five functions
# One function and one role per task (investigation_iam.tf). They share one package and one environment; what each may touch is the
# role's business, not the code's.
locals {
  # The E10 entry point is a sixth function, created only when the investigation AND ai.red_team_entry_points are on.
  red_team = local.inv && var.ai_red_team_entry_points
  inv_functions = merge({
    advance = { handler = "workflow_handlers.advance_handler", timeout = 120, memory = 512, purpose = "run the automatic steps (investigate, validate, verify, open the review, and the workitem for the review)" }
    wait    = { handler = "workflow_handlers.register_wait_handler", timeout = 15, memory = 256, purpose = "keep the wait token while a person decides" }
    resume  = { handler = "workflow_handlers.resume_handler", timeout = 90, memory = 512, purpose = "apply a decision, recheck, send the unchanged request to the specialist" }
    expire  = { handler = "workflow_handlers.expire_handler", timeout = 30, memory = 256, purpose = "end a review nobody answered in time (and close its workitem)" }
    chatend = { handler = "workflow_handlers.chat_end_handler", timeout = 30, memory = 256, purpose = "the patient's chat ended: open the review's workitem if the review is still open (EventBridge, from Genesys Cloud)" }
    handoff = { handler = "workflow_handlers.handoff_handler", timeout = 60, memory = 256, purpose = "a needs_person answer: move the chat to the review queue if the AVA did not hand off (invoked by the bridge)" }
    review  = { handler = "review_handler.handler", timeout = 20, memory = 256, purpose = "the reviewer's API (Genesys Cloud access token, role checked on every call)" }
    }, local.red_team ? {
    redteam = { handler = "workflow_handlers.red_team_handler", timeout = 60, memory = 256, purpose = "E10 red-team entry point: hostile text where a document's text goes (test deployments only)" }
    } : {}, local.live_connectors ? {
    connector = { handler = "workflow_handlers.connector_handler", timeout = 20, memory = 256, purpose = "the four document tools behind the AgentCore Gateway (MCP) target; scope from the stored task" }
  } : {})
  # What every function (and the bridge's version 2 route) needs to build the same pipeline.
  investigation_env = local.inv ? merge(local.evidence_governed_env, {
    INVESTIGATION_ENABLED                 = "true"
    INVESTIGATION_VERIFIER_ENABLED        = tostring(var.investigation_verifier_enabled)
    INVESTIGATION_LIVE_CONNECTORS_ENABLED = tostring(var.investigation_live_connectors_enabled)
    INVESTIGATION_CAP_TOOL_CALLS          = tostring(var.investigation_caps_tool_calls)
    INVESTIGATION_CAP_MODEL_TURNS         = tostring(var.investigation_caps_model_turns)
    INVESTIGATION_CAP_SECONDS             = tostring(var.investigation_caps_seconds)
    INVESTIGATION_CAP_TOKENS              = tostring(var.investigation_caps_tokens)
    INVESTIGATION_TABLE                   = aws_dynamodb_table.investigation[0].name
    INVESTIGATION_BUCKET                  = aws_s3_bucket.investigation[0].id
    INVESTIGATION_DLQ_URL                 = aws_sqs_queue.investigation_dlq[0].url
    INVESTIGATION_STATE_MACHINE_ARN       = local.state_machine_arn
    INVESTIGATION_REVIEWER_USER_ID        = coalesce(var.investigation_reviewer_user_id, "")
    INVESTIGATOR_RUNTIME_ARN              = aws_bedrockagentcore_agent_runtime.investigator[0].agent_runtime_arn
    CARECONNECT_AGENT_CONFIG_BUCKET       = aws_s3_bucket.agent.id
    CARECONNECT_AGENT_CONFIG_KEY          = aws_s3_object.investigation_config[0].key
    CARECONNECT_AGENT_CONFIG_VERSION      = aws_s3_object.investigation_config[0].version_id
    AGENT_RUNTIME_ARN                     = aws_bedrockagentcore_agent_runtime.agent.agent_runtime_arn
    EHR_READ_FUNCTION                     = local.ehr_read_function_name
    GENESYS_REGION                        = coalesce(var.genesys_region, "")
    GENESYS_SECRET_ARN                    = local.genesys_secret_arn # pragma: allowlist secret (an ARN reference, not a value)
    AI_LABEL                              = local.ai_label
    BRIDGE_CONFIG                         = local.bridge_config
    INVESTIGATION_HANDOFF_FUNCTION        = "${local.prefix}-inv-handoff" # the bridge invokes it asynchronously (handoff.py); a name, so no cycle
    INVESTIGATION_HANDOFF_CATEGORY        = coalesce(try(var.investigation_scenario.escalation.handoff_category, null), "")
  }, local.escalation_env) : {}
}
resource "aws_cloudwatch_log_group" "investigation" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs, states and outcomes, never document or patient text.
  for_each          = local.inv ? local.inv_functions : {}
  name              = "/aws/lambda/${local.prefix}-inv-${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.agent.arn
}
resource "aws_lambda_function" "investigation" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the functions call AWS APIs and Genesys Cloud only; a VPC would add endpoint and NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:Step Functions and API Gateway retry or report failures; the state machine dead-letters what can't finish.
  for_each         = local.inv ? local.inv_functions : {}
  function_name    = "${local.prefix}-inv-${each.key}"
  description      = "CareConnect evidence investigation: ${each.value.purpose}"
  role             = aws_iam_role.investigation[each.key].arn
  handler          = each.value.handler
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = each.value.memory
  timeout          = each.value.timeout
  filename         = data.archive_file.investigation[0].output_path
  source_code_hash = data.archive_file.investigation[0].output_base64sha256
  kms_key_arn      = aws_kms_key.agent.arn
  environment {
    variables = merge(local.investigation_env,
      each.key == "redteam" ? { RED_TEAM_ENABLED = "true" } : {},
      # The connector refuses calls from any other gateway.
    each.key == "connector" ? { INVESTIGATION_GATEWAY_ID = aws_bedrockagentcore_gateway.investigation[0].gateway_id } : {})
  }
  tracing_config {
    mode = "Active"
  }
  depends_on = [aws_cloudwatch_log_group.investigation, aws_iam_role_policy.investigation, terraform_data.checks]
}
# ----------------------------------------------------------------- the review API (reviewers, not Genesys Cloud data actions)
resource "aws_apigatewayv2_api" "reviews" {
  count         = local.inv ? 1 : 0
  name          = "${local.prefix}-reviews"
  description   = "CareConnect ${var.deployment_name}: the evidence review API. The caller's Genesys Cloud access token is checked on every call. Demo only."
  protocol_type = "HTTP"
  # The review panel is the only browser origin that may call it (the CloudFront domain, investigation_panel.tf).
  cors_configuration {
    allow_origins = ["https://${aws_cloudfront_distribution.panel[0].domain_name}"]
    allow_methods = ["GET", "POST", "OPTIONS"]
    allow_headers = ["authorization", "content-type"]
    max_age       = 600
  }
}
resource "aws_cloudwatch_log_group" "reviews_api" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; access logs hold no bodies, headers or tokens.
  count             = local.inv ? 1 : 0
  name              = "/aws/apigateway/${local.prefix}-reviews"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.agent.arn
}
resource "aws_apigatewayv2_stage" "reviews" {
  count       = local.inv ? 1 : 0
  api_id      = aws_apigatewayv2_api.reviews[0].id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_rate_limit  = 5
    throttling_burst_limit = 10
  }
  # Request metadata only: never bodies, headers or the token.
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.reviews_api[0].arn
    format = jsonencode({
      requestId = "$context.requestId", route = "$context.routeKey", status = "$context.status",
      latencyMs = "$context.integrationLatency",
    })
  }
}
resource "aws_apigatewayv2_integration" "reviews" {
  count                  = local.inv ? 1 : 0
  api_id                 = aws_apigatewayv2_api.reviews[0].id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.investigation["review"].invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 25000
}
locals {
  review_routes = local.inv ? {
    list   = "GET /reviews"
    view   = "GET /reviews/{task_id}"
    decide = "POST /reviews/{task_id}/decision"
    chat   = "GET /reviews/by-conversation/{conversation_id}"
    item   = "GET /reviews/by-workitem/{workitem_id}"
  } : {}
}
resource "aws_apigatewayv2_route" "reviews" {
  #checkov:skip=CKV_AWS_309:Genesys Cloud access tokens are opaque, not JWTs, so no gateway authorizer fits. The function resolves the token with Genesys Cloud, requires the reviewer role on every call, and fails closed.
  for_each  = local.review_routes
  api_id    = aws_apigatewayv2_api.reviews[0].id
  route_key = each.value
  target    = "integrations/${aws_apigatewayv2_integration.reviews[0].id}"
}
resource "aws_lambda_permission" "reviews_api" {
  count         = local.inv ? 1 : 0
  statement_id  = "AllowApiGatewayReviews"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.investigation["review"].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.reviews[0].execution_arn}/*/*"
}
