# ----------------------------------------------------------------- an optional warm-up ping for the bridge
#
# Off unless investigation.bridge_warmup_minutes is set (the default is null: nothing is created, no cost). When set, Amazon EventBridge
# Scheduler invokes the bridge every N minutes with the event {"careconnect_warmup": true}. The bridge answers it at once: it loads its code and
# reads, calls and writes nothing (no EHR, no Genesys Cloud, no model, no task) and logs an outcome only (src/bridge/handler.py). The point: the
# first patient call after a quiet spell took about 1.8 s against about 0.4 s warm (build/measure/g120-bridge-report.md), and Genesys Cloud
# data actions time out at about 20 s. Keeping an execution environment ready shortens that first call.
# Cost at 5 minutes: about 8,600 invocations a month. Scheduler's free tier (14 million invocations) covers the schedule; the Lambda
# time, requests and log lines come to about $0.05 a month at most. It is a ping, not provisioned concurrency: a burst can still start a
# new environment.
# Least privilege: the schedule's role may invoke this one function and nothing else, and only for this account's schedule.
locals {
  bridge_warmup = local.inv && var.investigation_bridge_warmup_minutes != null
}
data "aws_iam_policy_document" "bridge_warmup_trust" {
  count = local.bridge_warmup ? 1 : 0
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    # Confused deputy: only EventBridge Scheduler acting for this account.
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}
resource "aws_iam_role" "bridge_warmup" {
  count              = local.bridge_warmup ? 1 : 0
  name               = "${local.prefix}-bridge-warmup"
  assume_role_policy = data.aws_iam_policy_document.bridge_warmup_trust[0].json
}
data "aws_iam_policy_document" "bridge_warmup" {
  count = local.bridge_warmup ? 1 : 0
  statement {
    sid       = "InvokeTheBridgeOnly"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.bridge.arn]
  }
}
resource "aws_iam_role_policy" "bridge_warmup" {
  count  = local.bridge_warmup ? 1 : 0
  name   = "invoke-the-bridge"
  role   = aws_iam_role.bridge_warmup[0].id
  policy = data.aws_iam_policy_document.bridge_warmup[0].json
}
# A schedule can't carry tags itself; its group can, so the schedule is tagged (project, careconnect:module) through its own group.
resource "aws_scheduler_schedule_group" "bridge_warmup" {
  count = local.bridge_warmup ? 1 : 0
  name  = "${local.prefix}-bridge-warmup"
}
resource "aws_scheduler_schedule" "bridge_warmup" {
  count       = local.bridge_warmup ? 1 : 0
  name        = "${local.prefix}-bridge-warmup"
  group_name  = aws_scheduler_schedule_group.bridge_warmup[0].name
  description = "CareConnect ${var.deployment_name} module 04: keeps the prior authorization bridge ready. The event does nothing but answer. Demo only."
  # rate() wants the singular unit for 1.
  schedule_expression = var.investigation_bridge_warmup_minutes == 1 ? "rate(1 minute)" : "rate(${var.investigation_bridge_warmup_minutes} minutes)"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_lambda_function.bridge.arn
    role_arn = aws_iam_role.bridge_warmup[0].arn
    input    = jsonencode({ careconnect_warmup = true })
    retry_policy {
      maximum_retry_attempts = 0 # a missed ping is not worth a retry
    }
  }
}
