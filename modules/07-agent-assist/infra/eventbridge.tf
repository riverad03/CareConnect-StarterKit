# ----------------------------------------------------------------- module 06 -> module 07
#
# The integration point: module 06's insights bus. Patient utterances go to the
# suggest function; CallEnded goes to the delay queue, then the summary.

resource "aws_cloudwatch_event_rule" "utterances" {
  name           = "${local.prefix}-utterances"
  description    = "CareConnect: analyzed patient utterances for live suggestions; nurse utterances only warm the function"
  event_bus_name = local.insights_bus_name
  # The nurse's greeting starts a container before the patient speaks, so the
  # first suggestion doesn't pay the cold start. The function ignores nurse lines.
  event_pattern = jsonencode({
    source        = ["careconnect.transcripts"]
    "detail-type" = ["UtteranceAnalyzed"]
    detail        = { channel = ["patient", "nurse"] }
  })
  depends_on = [terraform_data.checks]
}

resource "aws_cloudwatch_event_target" "suggest" {
  rule           = aws_cloudwatch_event_rule.utterances.name
  event_bus_name = local.insights_bus_name
  arn            = aws_lambda_alias.suggest_live.arn # the SnapStart version
  input_path     = "$.detail"

  retry_policy {
    maximum_event_age_in_seconds = 60 # a live suggestion is of no use after a minute
    maximum_retry_attempts       = 2
  }
  dead_letter_config {
    arn = aws_sqs_queue.dlq.arn
  }
}

resource "aws_lambda_permission" "suggest_from_rule" {
  statement_id  = "AllowUtteranceAnalyzed"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.suggest.function_name
  qualifier     = aws_lambda_alias.suggest_live.name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.utterances.arn
}

resource "aws_cloudwatch_event_rule" "call_ended" {
  name           = "${local.prefix}-call-ended"
  description    = "CareConnect: call ended, for the draft call summary"
  event_bus_name = local.insights_bus_name
  event_pattern = jsonencode({
    source        = ["careconnect.transcripts"]
    "detail-type" = ["CallEnded"]
  })
  depends_on = [terraform_data.checks]
}

resource "aws_cloudwatch_event_target" "summary_queue" {
  rule           = aws_cloudwatch_event_rule.call_ended.name
  event_bus_name = local.insights_bus_name
  arn            = aws_sqs_queue.summary.arn
  input_path     = "$.detail"

  retry_policy {
    maximum_event_age_in_seconds = 600
    maximum_retry_attempts       = 3
  }
  dead_letter_config {
    arn = aws_sqs_queue.dlq.arn
  }
  depends_on = [aws_sqs_queue_policy.summary]
}

# ----------------------------------------------------------------- module 07 -> module 09

resource "aws_cloudwatch_event_bus" "assist" {
  #checkov:skip=CKV_AWS_389:AssistSuggested and CallSummarized carry IDs and counts only (no text); a CMK on the bus is optional hardening.
  name = "${local.prefix}-assist"
}
