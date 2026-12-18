# ----------------------------------------------------------------- the investigator's AgentCore Runtime
#
# A second runtime (HTTP protocol), separate from the A2A specialist, so the investigator's role can't reach the rules' agent and
# the specialist's role can't read documents. The state machine's "advance" function calls it with a task ID and nothing else.
# Build the package first: from modules/04-multi-agent, `uv run --python 3.12 python src/build_agent.py --investigator`.
resource "aws_s3_object" "investigator_code" {
  count       = local.inv ? 1 : 0
  bucket      = aws_s3_bucket.agent.id
  key         = "investigation/investigator.zip"
  source      = local.investigator_zip
  source_hash = fileexists(local.investigator_zip) ? filemd5(local.investigator_zip) : null
  kms_key_id  = aws_kms_key.agent.arn
  depends_on  = [aws_s3_bucket_versioning.agent, aws_s3_bucket_server_side_encryption_configuration.agent, terraform_data.checks]
}
resource "aws_bedrockagentcore_agent_runtime" "investigator" {
  count              = local.inv ? 1 : 0
  agent_runtime_name = local.investigator_runtime_name
  description        = "CareConnect ${var.deployment_name} step 3: evidence investigator (bounded tool loop over synthetic documents). Demo only."
  role_arn           = aws_iam_role.investigator[0].arn
  agent_runtime_artifact {
    code_configuration {
      entry_point = ["main.py"]
      runtime     = "PYTHON_3_12"
      code {
        s3 {
          bucket     = aws_s3_bucket.agent.id
          prefix     = aws_s3_object.investigator_code[0].key
          version_id = aws_s3_object.investigator_code[0].version_id
        }
      }
    }
  }
  protocol_configuration {
    server_protocol = "HTTP"
  }
  network_configuration {
    network_mode = "PUBLIC" # demo-only: no VPC; the runtime calls only AWS APIs
  }
  # One investigation takes under a minute: close idle sessions after 2 minutes and any session after 15.
  lifecycle_configuration = [{
    idle_runtime_session_timeout = 120
    max_lifetime                 = 900
  }]
  environment_variables = merge(local.evidence_governed_env, {
    INVESTIGATION_ENABLED                 = "true"
    INVESTIGATION_LIVE_CONNECTORS_ENABLED = tostring(local.live_connectors)
    INVESTIGATION_GATEWAY_URL             = local.live_connectors ? aws_bedrockagentcore_gateway.investigation[0].gateway_url : ""
    INVESTIGATION_CAP_TOOL_CALLS          = tostring(var.investigation_caps_tool_calls)
    INVESTIGATION_CAP_MODEL_TURNS         = tostring(var.investigation_caps_model_turns)
    INVESTIGATION_CAP_SECONDS             = tostring(var.investigation_caps_seconds)
    INVESTIGATION_CAP_TOKENS              = tostring(var.investigation_caps_tokens)
    INVESTIGATION_TABLE                   = aws_dynamodb_table.investigation[0].name
    INVESTIGATION_BUCKET                  = aws_s3_bucket.investigation[0].id
    CARECONNECT_AGENT_CONFIG_BUCKET       = aws_s3_bucket.agent.id
    CARECONNECT_AGENT_CONFIG_KEY          = aws_s3_object.investigation_config[0].key
    CARECONNECT_AGENT_CONFIG_VERSION      = aws_s3_object.investigation_config[0].version_id
  })
  depends_on = [aws_iam_role_policy.investigator, terraform_data.checks]
}
resource "aws_cloudwatch_log_group" "investigator" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold IDs, states, counts and outcomes, never queries or document text.
  count             = local.inv ? 1 : 0
  name              = "/aws/bedrock-agentcore/runtimes/${aws_bedrockagentcore_agent_runtime.investigator[0].agent_runtime_id}-DEFAULT"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.agent.arn
}
