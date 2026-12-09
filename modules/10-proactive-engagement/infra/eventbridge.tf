# ----------------------------------------------------------------- the hand-off from module 02
#
# Module 02 publishes FollowUpPlanned on its follow-up bus when a wrap-up plans
# reminders. This rule sends those events to the planner. Module 02 doesn't
# change: it doesn't know module 10 exists.

locals {
  plan_rule_name = "${local.prefix}-plan"
  plan_rule_arn  = "arn:${local.partition}:events:${local.region}:${local.account_id}:rule/${local.followup_bus_name}/${local.plan_rule_name}"
}

resource "aws_cloudwatch_event_rule" "plan" {
  name           = local.plan_rule_name
  description    = "CareConnect FollowUpPlanned events with reminders to schedule"
  event_bus_name = local.followup_bus_name
  event_pattern = jsonencode({
    source        = ["careconnect.followup"]
    "detail-type" = ["FollowUpPlanned"]
  })
  depends_on = [terraform_data.checks]
}

resource "aws_cloudwatch_event_target" "planner" {
  rule           = aws_cloudwatch_event_rule.plan.name
  event_bus_name = local.followup_bus_name
  arn            = aws_lambda_function.fn["planner"].arn

  retry_policy {
    maximum_event_age_in_seconds = 3600
    maximum_retry_attempts       = 4
  }

  dead_letter_config {
    arn = aws_sqs_queue.dlq.arn
  }
}

resource "aws_lambda_permission" "planner_from_rule" {
  statement_id  = "AllowFollowUpPlanned"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.fn["planner"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.plan.arn
}
