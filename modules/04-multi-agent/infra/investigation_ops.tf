# ----------------------------------------------------------------- alarms
#
# No notification target is attached: this module has no SNS topic, and which channel to page is yours to choose. Each alarm shows in
# the CloudWatch console; add alarm_actions in your own copy. Every alarm watches an ID or a count, never text.
locals {
  # Counted from the structured logs (IDs, states and outcomes only).
  investigation_log_metrics = local.inv ? {
    ReviewsExpired = {
      group   = aws_cloudwatch_log_group.investigation["expire"].name
      pattern = "{ $.event = \"investigation_move\" && $.state = \"EXPIRED\" }"
    }
    GuardrailBlocksAdvance = {
      group   = aws_cloudwatch_log_group.investigation["advance"].name
      pattern = "{ $.event = \"ai_call\" && $.outcome = \"blocked\" }"
    }
    GuardrailBlocksInvestigator = {
      group   = aws_cloudwatch_log_group.investigator[0].name
      pattern = "{ $.event = \"ai_call\" && $.outcome = \"blocked\" }"
    }
  } : {}
}
resource "aws_cloudwatch_log_metric_filter" "investigation" {
  for_each       = local.investigation_log_metrics
  name           = "${local.prefix}-${each.key}"
  log_group_name = each.value.group
  pattern        = each.value.pattern
  metric_transformation {
    name      = each.key
    namespace = "CareConnect/${local.module}"
    value     = "1"
  }
}
resource "aws_cloudwatch_metric_alarm" "investigation_log" {
  for_each            = local.investigation_log_metrics
  alarm_name          = "${local.prefix}-${each.key}"
  alarm_description   = each.key == "ReviewsExpired" ? "A review waited out its whole time limit with nobody deciding it. Nothing was decided; a person still needs to look." : "The PHI guardrail blocked a model call or a tool result during an investigation."
  namespace           = "CareConnect/${local.module}"
  metric_name         = each.key
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  depends_on          = [aws_cloudwatch_log_metric_filter.investigation]
}
resource "aws_cloudwatch_metric_alarm" "investigation_dlq" {
  count               = local.inv ? 1 : 0
  alarm_name          = "${local.prefix}-investigation-dlq"
  alarm_description   = "Something could not finish and its task ID is in the dead-letter queue."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.investigation_dlq[0].name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}
resource "aws_cloudwatch_metric_alarm" "investigation_executions" {
  for_each            = local.inv ? toset(["ExecutionsFailed", "ExecutionsTimedOut", "ExecutionsAborted"]) : toset([])
  alarm_name          = "${local.prefix}-investigation-${each.key}"
  alarm_description   = "Step Functions reports ${each.key} for the evidence investigation."
  namespace           = "AWS/States"
  metric_name         = each.key
  dimensions          = { StateMachineArn = aws_sfn_state_machine.investigation[0].arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}
resource "aws_cloudwatch_metric_alarm" "investigation_function_errors" {
  for_each            = local.inv ? local.inv_functions : {}
  alarm_name          = "${local.prefix}-inv-${each.key}-errors"
  alarm_description   = "The ${each.key} function raised an error."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.investigation[each.key].function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}
# ----------------------------------------------------------------- live connectors: an AgentCore Gateway (MCP) target (PLAN ONLY)
#
# The four document tools (search, read, metadata, related) as MCP tools on an AgentCore Gateway, served by this module's connector
# Lambda (src/investigation/connector.py). submit_evidence_packet is not a data tool and stays inside the investigator's loop.
#
# THE GATEWAY DOES NOT CARRY THE PATIENT SCOPE, so the connector rebuilds it. The investigator's code (never the model) sends the task
# ID in the x-careconnect-task header, the only header this target forwards. The connector loads that task, refuses unless it is
# INVESTIGATING under the deployed rules version, and takes the patient, criterion and source types from it. Inbound auth is IAM: only
# the investigator's role may call the gateway, and only the gateway's role may invoke the connector.
#
# Still refused by the parameters check (capabilities.yaml investigation.live_connectors_built: false) until it has been applied and
# tried in a sandbox. Plan only.
locals {
  live_connectors = local.inv && var.investigation_live_connectors_enabled
  mcp_tools = {
    for name in ["search_patient_documents", "read_document_passages", "get_document_metadata", "get_related_documents"] : name => {
      description = "Evidence investigation tool ${name}. Input is checked against schemas/${name}.input.schema.json."
      schema      = jsondecode(file("${path.module}/../schemas/${name}.input.schema.json"))
    }
  }
}
data "aws_iam_policy_document" "gateway_trust" {
  count = local.live_connectors ? 1 : 0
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
  }
}
resource "aws_iam_role" "gateway" {
  count              = local.live_connectors ? 1 : 0
  name               = "${local.prefix}-investigation-gateway"
  assume_role_policy = data.aws_iam_policy_document.gateway_trust[0].json
}
data "aws_iam_policy_document" "gateway" {
  count = local.live_connectors ? 1 : 0
  statement {
    sid       = "CallTheConnectorOnly"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.investigation["connector"].arn]
  }
}
resource "aws_iam_role_policy" "gateway" {
  count  = local.live_connectors ? 1 : 0
  name   = "investigation-gateway"
  role   = aws_iam_role.gateway[0].id
  policy = data.aws_iam_policy_document.gateway[0].json
}
resource "aws_bedrockagentcore_gateway" "investigation" {
  count           = local.live_connectors ? 1 : 0
  name            = "${replace(local.prefix, "_", "-")}-investigation"
  description     = "CareConnect ${var.deployment_name}: document tools for the evidence investigation (MCP). Demo only; plan only."
  authorizer_type = "AWS_IAM" # the investigator's role signs its calls (SigV4); no inbound JWT
  protocol_type   = "MCP"
  role_arn        = aws_iam_role.gateway[0].arn
}
resource "aws_bedrockagentcore_gateway_target" "documents" {
  count              = local.live_connectors ? 1 : 0
  name               = "documents"
  description        = "The four document tools, served by the connector Lambda."
  gateway_identifier = aws_bedrockagentcore_gateway.investigation[0].gateway_id
  credential_provider_configuration {
    gateway_iam_role {}
  }
  # The one header forwarded to the connector: the task ID the investigator's code sets. Nothing else the caller sends gets through.
  metadata_configuration {
    allowed_request_headers = ["x-careconnect-task"]
  }
  target_configuration {
    mcp {
      lambda {
        lambda_arn = aws_lambda_function.investigation["connector"].arn
        tool_schema {
          dynamic "inline_payload" {
            for_each = local.mcp_tools
            content {
              name        = inline_payload.key
              description = inline_payload.value.description
              input_schema {
                type = "object"
                # Top-level properties only: the gateway's schema blocks don't take the full JSON Schema. The connector validates the
                # whole input against schemas/<tool>.input.schema.json itself.
                dynamic "property" {
                  for_each = inline_payload.value.schema.properties
                  content {
                    name        = property.key
                    type        = property.value.type
                    description = lookup(property.value, "description", property.key)
                    required    = contains(inline_payload.value.schema.required, property.key)
                    dynamic "items" {
                      for_each = property.value.type == "array" ? [property.value.items] : []
                      content {
                        type = items.value.type
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
