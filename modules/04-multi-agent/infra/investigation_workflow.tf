# ----------------------------------------------------------------- the state machine (Step Functions Standard)
#
#   Advance        run the automatic steps. A task that reaches REVIEW_PENDING waits for a person; anything else is done.
#   WaitForReview  pause until the review API wakes it (waitForTaskToken), for at most the review's time limit.
#   Resume         apply the decision, recheck, ask the specialist. A recheck that opens a new review goes back to the wait.
#   Expire         the wait ran out. EXPIRED is not an answer.
#   DeadLetter     anything that can't finish: the task ID and a reason code go to the queue, then the execution fails.
#
# Payloads carry a task ID and a state name, never text. A failure's error and cause are dropped (ResultPath null) instead of being
# copied into the execution history. The execution name is the task ID, so a duplicate start is refused.
locals {
  # The error classes Lambda raises for its own reasons (throttling, a cold start failing): worth retrying. A function's own
  # errors (a bad event, a refused step) are not, and go straight to the dead letter.
  lambda_retry = [{
    ErrorEquals     = ["Lambda.ServiceException", "Lambda.AWSLambdaException", "Lambda.SdkClientException", "Lambda.TooManyRequestsException"]
    IntervalSeconds = 2
    MaxAttempts     = 3
    BackoffRate     = 2
    JitterStrategy  = "FULL"
  }]
  workflow_definition = local.inv ? jsonencode({
    Comment        = "CareConnect evidence investigation (spec 04-evidence-investigation). Task IDs and state names only."
    StartAt        = "Advance"
    TimeoutSeconds = local.review_ttl_seconds * 3 # a review may be asked again once; nothing runs longer than this
    States = {
      Advance = {
        Type     = "Task"
        Resource = "arn:${local.partition}:states:::lambda:invoke"
        Parameters = {
          FunctionName = aws_lambda_function.investigation["advance"].arn
          "Payload.$"  = "$"
        }
        ResultSelector = { "task_id.$" = "$.Payload.task_id", "state.$" = "$.Payload.state" }
        Retry          = local.lambda_retry
        Catch          = [{ ErrorEquals = ["States.ALL"], ResultPath = null, Next = "DeadLetter" }]
        Next           = "AfterAdvance"
      }
      AfterAdvance = {
        Type    = "Choice"
        Choices = [{ Variable = "$.state", StringEquals = "REVIEW_PENDING", Next = "WaitForReview" }]
        Default = "Done"
      }
      WaitForReview = {
        Type     = "Task"
        Resource = "arn:${local.partition}:states:::lambda:invoke.waitForTaskToken"
        Parameters = {
          FunctionName = aws_lambda_function.investigation["wait"].arn
          Payload      = { "task_id.$" = "$.task_id", "token.$" = "$$.Task.Token" }
        }
        TimeoutSeconds = local.review_ttl_seconds
        ResultPath     = null
        Retry          = local.lambda_retry
        Catch = [
          { ErrorEquals = ["States.Timeout"], ResultPath = null, Next = "Expire" },
          { ErrorEquals = ["States.ALL"], ResultPath = null, Next = "DeadLetter" },
        ]
        Next = "Resume"
      }
      Resume = {
        Type     = "Task"
        Resource = "arn:${local.partition}:states:::lambda:invoke"
        Parameters = {
          FunctionName = aws_lambda_function.investigation["resume"].arn
          "Payload.$"  = "$"
        }
        ResultSelector = { "task_id.$" = "$.Payload.task_id", "state.$" = "$.Payload.state" }
        Retry          = local.lambda_retry
        Catch          = [{ ErrorEquals = ["States.ALL"], ResultPath = null, Next = "DeadLetter" }]
        Next           = "AfterResume"
      }
      AfterResume = {
        Type    = "Choice"
        Choices = [{ Variable = "$.state", StringEquals = "REVIEW_PENDING", Next = "WaitForReview" }]
        Default = "Done"
      }
      Expire = {
        Type     = "Task"
        Resource = "arn:${local.partition}:states:::lambda:invoke"
        Parameters = {
          FunctionName = aws_lambda_function.investigation["expire"].arn
          "Payload.$"  = "$"
        }
        ResultSelector = { "task_id.$" = "$.Payload.task_id", "state.$" = "$.Payload.state" }
        Retry          = local.lambda_retry
        Catch          = [{ ErrorEquals = ["States.ALL"], ResultPath = null, Next = "DeadLetter" }]
        Next           = "Done"
      }
      DeadLetter = {
        Type     = "Task"
        Resource = "arn:${local.partition}:states:::sqs:sendMessage"
        Parameters = {
          QueueUrl    = aws_sqs_queue.investigation_dlq[0].url
          MessageBody = { "task_id.$" = "$.task_id", reason_code = "workflow_failed", "at.$" = "$$.State.EnteredTime" }
        }
        ResultPath = null
        Next       = "Failed"
      }
      Failed = { Type = "Fail", Error = "WorkflowFailed", Cause = "A step could not finish. The task ID is in the dead-letter queue." }
      Done   = { Type = "Succeed" }
    }
  }) : "{}"
}
resource "aws_cloudwatch_log_group" "workflow" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; with include_execution_data false the log holds step names and errors, never payloads.
  count             = local.inv ? 1 : 0
  name              = "/aws/vendedlogs/states/${local.state_machine_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.agent.arn
}
resource "aws_sfn_state_machine" "investigation" {
  count      = local.inv ? 1 : 0
  name       = local.state_machine_name
  role_arn   = aws_iam_role.workflow[0].arn
  type       = "STANDARD"
  definition = local.workflow_definition
  logging_configuration {
    log_destination        = "${aws_cloudwatch_log_group.workflow[0].arn}:*"
    include_execution_data = false # step names and errors only
    level                  = "ERROR"
  }
  tracing_configuration {
    enabled = true
  }
  # History holds task IDs, states and the one-time wait tokens: encrypted with this module's key.
  encryption_configuration {
    type                              = "CUSTOMER_MANAGED_KMS_KEY"
    kms_key_id                        = aws_kms_key.agent.arn
    kms_data_key_reuse_period_seconds = 300
  }
  depends_on = [aws_iam_role_policy.workflow]
}
