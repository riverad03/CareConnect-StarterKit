# ----------------------------------------------------------------- a CloudWatch dashboard for the investigation
#
# Live numbers for what scripts/release/e_investigation.py --only measure reports once: investigations by outcome, turns, tokens, duration
# (p50 and p95), reviews open and decided, the dead-letter queue and the bridge's latency. Every widget reads IDs, states, counts and
# durations from the structured logs and from metrics: nothing here can show any document text or patient value. Created only when
# the investigation is on.
locals {
  dash_investigator_group = local.inv ? aws_cloudwatch_log_group.investigator[0].name : ""
  dash_advance_groups     = local.inv ? [for n in ["advance", "resume", "expire"] : aws_cloudwatch_log_group.investigation[n].name] : []
  investigation_dashboard = local.inv ? {
    widgets = [
      {
        type = "log", x = 0, y = 0, width = 12, height = 6
        properties = {
          title  = "Investigations by outcome (state entered)"
          region = local.region
          view   = "bar"
          query  = "SOURCE '${join("' | SOURCE '", local.dash_advance_groups)}' | filter event = \"investigation_move\" and state in [\"REVIEW_PENDING\", \"DECIDED\", \"UNRESOLVED\", \"NEEDS_INFO\", \"FAILED\", \"EXPIRED\"] | stats count() as moves by state"
        }
      },
      {
        type = "log", x = 12, y = 0, width = 12, height = 6
        properties = {
          title  = "Reviews: created, and what happened to them (reason codes)"
          region = local.region
          view   = "bar"
          query  = "SOURCE '${join("' | SOURCE '", local.dash_advance_groups)}' | filter event = \"investigation_move\" and (state = \"REVIEW_PENDING\" or from_state = \"REVIEW_PENDING\") | stats count() as moves by from_state, state, reason_code"
        }
      },
      {
        type = "log", x = 0, y = 6, width = 12, height = 6
        properties = {
          title  = "Model turns, tool calls and tokens per investigation"
          region = local.region
          view   = "table"
          query  = "SOURCE '${local.dash_investigator_group}' | filter event = \"investigation_loop\" | stats count() as investigations, avg(model_turns) as avg_turns, avg(tool_calls) as avg_tools, avg(tokens) as avg_tokens, max(tokens) as max_tokens by stop_reason"
        }
      },
      {
        type = "log", x = 12, y = 6, width = 12, height = 6
        properties = {
          title  = "Investigation duration p50 and p95 (ms)"
          region = local.region
          view   = "timeSeries"
          query  = "SOURCE '${local.dash_investigator_group}' | filter event = \"investigation_loop\" | stats pct(duration_ms, 50) as p50_ms, pct(duration_ms, 95) as p95_ms by bin(1h)"
        }
      },
      {
        type = "metric", x = 0, y = 12, width = 8, height = 6
        properties = {
          title   = "Reviews and tasks that could not finish (dead-letter queue, messages)"
          region  = local.region
          view    = "timeSeries"
          stat    = "Maximum"
          period  = 300
          metrics = [["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.investigation_dlq[0].name]]
        }
      },
      {
        type = "metric", x = 8, y = 12, width = 8, height = 6
        properties = {
          title  = "Workflow executions"
          region = local.region
          view   = "timeSeries"
          stat   = "Sum"
          period = 300
          metrics = [
            ["AWS/States", "ExecutionsStarted", "StateMachineArn", aws_sfn_state_machine.investigation[0].arn],
            [".", "ExecutionsSucceeded", ".", "."],
            [".", "ExecutionsFailed", ".", "."],
            [".", "ExecutionsTimedOut", ".", "."],
          ]
        }
      },
      {
        type = "metric", x = 16, y = 12, width = 8, height = 6
        properties = {
          title  = "Bridge answer latency (ms, p50 and p95)"
          region = local.region
          view   = "timeSeries"
          period = 300
          metrics = [
            ["AWS/Lambda", "Duration", "FunctionName", aws_lambda_function.bridge.function_name, { stat = "p50" }],
            ["...", { stat = "p95" }],
          ]
        }
      },
      {
        type = "metric", x = 0, y = 18, width = 12, height = 6
        properties = {
          # AWS/Bedrock publishes an application inference profile's metrics under its ID (the ARN's last part), not the ARN.
          title   = "Investigation model tokens (the application inference profile)"
          region  = local.region
          view    = "timeSeries"
          stat    = "Sum"
          period  = 300
          metrics = [["AWS/Bedrock", "InputTokenCount", "ModelId", element(split("/", aws_bedrock_inference_profile.investigation[0].arn), 1)], [".", "OutputTokenCount", ".", "."]]
        }
      },
      {
        type = "metric", x = 12, y = 18, width = 12, height = 6
        properties = {
          title   = "Reviews expired and guardrail blocks"
          region  = local.region
          view    = "timeSeries"
          stat    = "Sum"
          period  = 300
          metrics = [for k in sort(keys(local.investigation_log_metrics)) : ["CareConnect/${local.module}", k]]
        }
      },
    ]
  } : {}
}
resource "aws_cloudwatch_dashboard" "investigation" {
  count          = local.inv ? 1 : 0
  dashboard_name = "${local.prefix}-investigation"
  dashboard_body = jsonencode(local.investigation_dashboard)
}
