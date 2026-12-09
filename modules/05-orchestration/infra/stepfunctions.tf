# ----------------------------------------------------------------- the triage workflow (AWS side)
#
# An Express state machine, run synchronously by the entry function, so the
# Genesys Cloud workflow gets its answer in a few seconds. Each step is the
# same Lambda function with a different "step":
#
#   Gather -> Decide -> Summarize -> Record -> Publish
#      \         \          \ (fails)              ^
#       \         \          NoSummary ------------|  fixed "summary unavailable" text
#        \-------- FailSafe (highest level, "triage unavailable") -> Record -> Publish
#
# Any failure before Publish still ends in Publish: the nurse always gets a
# level. The patient is already in the Nurse Line queue, so a failure can
# only mean less information for the nurse, never a patient left in
# self-service.
#
# Logging: errors only, without execution data. The state carries the
# patient's words between steps; they must not land in a log.

locals {
  lambda_retry = [{
    ErrorEquals     = ["Lambda.ServiceException", "Lambda.AWSLambdaException", "Lambda.SdkClientException", "Lambda.TooManyRequestsException"]
    IntervalSeconds = 1
    MaxAttempts     = 2
    BackoffRate     = 2
  }]
  catch_all = [{ ErrorEquals = ["States.ALL"], ResultPath = "$.error" }]

  task = { for step in ["gather", "decide", "summarize", "record", "publish"] : step => {
    Type       = "Task"
    Resource   = aws_lambda_function.steps.arn
    Parameters = { step = step, "state.$" = "$" }
    Retry      = local.lambda_retry
  } }

  state_machine = {
    Comment = "CareConnect ${var.deployment_name} step 4: triage a conversation in the triage queue."
    StartAt = "Gather"
    States = {
      Gather = merge(local.task.gather, {
        ResultPath = "$.gathered"
        Catch      = [merge(local.catch_all[0], { Next = "FailSafe" })]
        Next       = "Decide"
      })
      Decide = merge(local.task.decide, {
        ResultPath = "$.decision"
        Catch      = [merge(local.catch_all[0], { Next = "FailSafe" })]
        Next       = "Summarize"
      })
      Summarize = merge(local.task.summarize, {
        ResultPath = "$.summary"
        Catch      = [merge(local.catch_all[0], { Next = "NoSummary" })]
        Next       = "Record"
      })
      NoSummary = {
        Type       = "Pass"
        Result     = { status = "unavailable", text = var.triage_texts.summary_unavailable }
        ResultPath = "$.summary"
        Next       = "Record"
      }
      FailSafe = {
        Type = "Pass"
        Parameters = {
          "conversation_id.$" = "$.conversation_id"
          decision            = { level = local.highest, rule_ids = [], reasons = [], status = "triage_unavailable" }
          summary             = { status = "unavailable", text = var.triage_texts.triage_unavailable }
        }
        Next = "Record"
      }
      Record = merge(local.task.record, {
        ResultPath = null # keep the state as it was
        Catch      = [{ ErrorEquals = ["States.ALL"], ResultPath = "$.record_error", Next = "Publish" }]
        Next       = "Publish"
      })
      Publish = merge(local.task.publish, {
        ResultPath = "$" # the execution's output is {status, level}
        End        = true
      })
    }
  }
}

resource "aws_cloudwatch_log_group" "states" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; errors only, without execution data.
  name              = "/aws/vendedlogs/states/${local.prefix}-triage"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.triage.arn
}

resource "aws_sfn_state_machine" "triage" {
  name       = "${local.prefix}-triage"
  type       = "EXPRESS"
  role_arn   = aws_iam_role.states.arn
  definition = jsonencode(local.state_machine)

  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.states.arn}:*"
    include_execution_data = false
    level                  = "ERROR"
  }

  tracing_configuration {
    enabled = true
  }

  encryption_configuration {
    type                              = "CUSTOMER_MANAGED_KMS_KEY"
    kms_key_id                        = aws_kms_key.triage.arn
    kms_data_key_reuse_period_seconds = 300
  }

  depends_on = [aws_iam_role_policy.states]
}
