# ----------------------------------------------------------------- the A2A agent on AgentCore Runtime
#
# A code-configuration runtime (Python 3.12, arm64) serving the A2A protocol on
# port 9000. Inbound auth is IAM (SigV4), the default when no JWT authorizer is
# set: only principals with bedrock-agentcore:InvokeAgentRuntime on this
# runtime (the bridge's role) can call it.

data "aws_iam_policy_document" "agent_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock-agentcore.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${local.partition}:bedrock-agentcore:${local.region}:${local.account_id}:*"]
    }
  }
}

resource "aws_iam_role" "agent" {
  name               = "${local.prefix}-pa-agent"
  assume_role_policy = data.aws_iam_policy_document.agent_trust.json
}

data "aws_iam_policy_document" "agent" {
  statement {
    sid       = "InvokeModelOnlyWithThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"] # Converse uses these
    resources = local.model_arns
    condition {
      test     = "StringEquals"
      variable = "bedrock:GuardrailIdentifier"
      values   = ["${local.guardrail_arn}:${local.guardrail_version}"]
    }
  }

  statement {
    sid       = "ApplyThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [local.guardrail_arn]
  }

  statement {
    sid       = "WriteAiActionRecords"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.ai_audit_log_group_arn}:*"]
  }

  statement {
    sid       = "ReadOwnCodeAndConfig"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = ["${aws_s3_bucket.agent.arn}/agent/*"]
  }

  statement {
    sid       = "DecryptThroughS3"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.agent.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${local.region}.amazonaws.com"]
    }
  }

  statement {
    # The log group is created below with the runtime's ID; the role can't create others.
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["arn:${local.partition}:logs:${local.region}:${local.account_id}:log-group:/aws/bedrock-agentcore/runtimes/${local.runtime_name}-*"]
  }

  statement {
    # AgentCore gets a workload access token for each invocation, for its own identity features.
    sid     = "WorkloadAccessTokens"
    effect  = "Allow"
    actions = ["bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT", "bedrock-agentcore:GetWorkloadAccessTokenForUserId"]
    resources = [
      "arn:${local.partition}:bedrock-agentcore:${local.region}:${local.account_id}:workload-identity-directory/default",
      "arn:${local.partition}:bedrock-agentcore:${local.region}:${local.account_id}:workload-identity-directory/default/workload-identity/${local.runtime_name}-*",
    ]
  }
}

resource "aws_iam_role_policy" "agent" {
  name   = "pa-agent"
  role   = aws_iam_role.agent.id
  policy = data.aws_iam_policy_document.agent.json
}

resource "aws_bedrockagentcore_agent_runtime" "agent" {
  agent_runtime_name = local.runtime_name
  description        = "CareConnect ${var.deployment_name} step 3: prior authorization agent (A2A, fictional rules). Demo only."
  role_arn           = aws_iam_role.agent.arn

  agent_runtime_artifact {
    code_configuration {
      entry_point = ["main.py"]
      runtime     = "PYTHON_3_12"
      code {
        s3 {
          bucket     = aws_s3_bucket.agent.id
          prefix     = aws_s3_object.agent_code.key
          version_id = aws_s3_object.agent_code.version_id
        }
      }
    }
  }

  protocol_configuration {
    server_protocol = "A2A"
  }

  network_configuration {
    network_mode = "PUBLIC" # demo-only: no VPC; the agent calls only AWS APIs
  }

  # Sessions bill memory while they're open. A check takes seconds, so close
  # idle sessions after 2 minutes (the default is 15) and any session after an hour.
  lifecycle_configuration = [{
    idle_runtime_session_timeout = 120
    max_lifetime                 = 3600
  }]

  environment_variables = merge(local.governed_env, {
    CARECONNECT_AGENT_CONFIG_BUCKET = aws_s3_bucket.agent.id
    CARECONNECT_AGENT_CONFIG_KEY    = aws_s3_object.agent_config.key
    # A new rules version gives the runtime a new version, so new sessions read it.
    CARECONNECT_AGENT_CONFIG_VERSION = aws_s3_object.agent_config.version_id
  })

  depends_on = [aws_iam_role_policy.agent, terraform_data.checks]
}

# AgentCore writes the agent's stdout to this group. Created here (encrypted,
# short retention, data protection) before the first invocation, and removed on destroy.
resource "aws_cloudwatch_log_group" "agent" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold field names, determinations and IDs.
  name              = "/aws/bedrock-agentcore/runtimes/${aws_bedrockagentcore_agent_runtime.agent.agent_runtime_id}-DEFAULT"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.agent.arn
}
