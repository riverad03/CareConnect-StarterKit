# ----------------------------------------------------------------- modules 06 and 07 -> module 09
#
# The integration point on the AWS side: module 06's insights bus and module
# 07's assist bus. The push function gets the whole event (detail-type says
# which) and reads the text from their tables only when an agent is listening.

locals {
  push_rules = {
    transcripts = { bus = local.insights_bus_name, source = "careconnect.transcripts", types = ["UtteranceAnalyzed", "CallEnded"] }
    assist      = { bus = local.assist_bus_name, source = "careconnect.assist", types = ["AssistSuggested", "CallSummarized"] }
  }
  push_rule_arns = [for k, r in local.push_rules :
  "arn:${local.partition}:events:${local.region}:${local.account_id}:rule/${r.bus}/${local.prefix}-${k}"]
}

resource "aws_cloudwatch_event_rule" "push" {
  for_each       = local.push_rules
  name           = "${local.prefix}-${each.key}"
  description    = "CareConnect: ${join(", ", each.value.types)} to the agent app"
  event_bus_name = each.value.bus
  event_pattern = jsonencode({
    source        = [each.value.source]
    "detail-type" = each.value.types
  })
  depends_on = [terraform_data.checks]
}

resource "aws_cloudwatch_event_target" "push" {
  for_each       = local.push_rules
  rule           = aws_cloudwatch_event_rule.push[each.key].name
  event_bus_name = each.value.bus
  arn            = aws_lambda_function.push.arn

  retry_policy {
    maximum_event_age_in_seconds = 60 # a live update is of no use after a minute
    maximum_retry_attempts       = 2
  }
  dead_letter_config {
    arn = aws_sqs_queue.dlq.arn
  }
}

resource "aws_lambda_permission" "push_from_rules" {
  for_each      = local.push_rules
  statement_id  = "AllowEvents-${each.key}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.push.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.push[each.key].arn
}
