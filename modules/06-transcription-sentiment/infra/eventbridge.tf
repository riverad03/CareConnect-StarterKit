# ----------------------------------------------------------------- Genesys Cloud -> AWS
#
# Genesys Cloud transcribes the call (voice transcription, low latency) and its
# Amazon EventBridge integration publishes each utterance to a partner event
# bus in this account. This module subscribes to the transcription topic only.
#
# With transcription_genesys_events = false (AWS-only mode) this section isn't
# created: no integration, partner bus, rule or org check. The table, the
# insights bus and the analyzer stay, and src/transcripts/try_it.py sends the
# events the rule would deliver.

resource "genesyscloud_integration" "eventbridge" {
  count            = var.transcription_genesys_events ? 1 : 0
  intended_state   = "ENABLED"
  integration_type = "amazon-eventbridge-source"

  config {
    name = "CareConnect transcripts (${var.deployment_name})"
    properties = jsonencode({
      awsAccountId      = local.account_id
      awsAccountRegion  = local.region
      eventSourceSuffix = local.event_source_suffix
      eventFilter       = ["v2.conversations.{id}.transcription"]
    })
    advanced = jsonencode({})
    notes    = "CareConnect ${var.deployment_name} module 06. Demo only."
  }
  depends_on = [terraform_data.checks, terraform_data.org_transcription_setting]
}

# The partner event source appears a few seconds after the integration is created.
resource "terraform_data" "wait_for_event_source" {
  count = var.transcription_genesys_events ? 1 : 0
  input = local.event_source_name
  provisioner "local-exec" {
    interpreter = ["bash", "-c"]
    environment = { SOURCE_NAME = local.event_source_name, AWS_REGION = local.region }
    command     = <<-EOT
      for i in $(seq 1 36); do
        state=$(aws events describe-event-source --name "$SOURCE_NAME" --region "$AWS_REGION" --query State --output text 2>/dev/null)
        if [ "$state" = "PENDING" ] || [ "$state" = "ACTIVE" ]; then echo "partner event source is $state"; exit 0; fi
        sleep 5
      done
      echo "partner event source $SOURCE_NAME didn't appear; check the integration in Genesys Cloud" >&2
      exit 1
    EOT
  }
  depends_on = [genesyscloud_integration.eventbridge]
}

resource "aws_cloudwatch_event_bus" "genesys" {
  #checkov:skip=CKV_AWS_389:Partner event bus created from Genesys Cloud's event source; a CMK on it is optional hardening. Events go straight to the function and the encrypted table.
  count             = var.transcription_genesys_events ? 1 : 0
  name              = local.event_source_name
  event_source_name = local.event_source_name
  depends_on        = [terraform_data.wait_for_event_source]
}

# ----------------------------------------------------------------- filter
#
# Only final utterances and session start/end reach the function. The target
# passes just the event body (conversation, transcripts or status).

locals {
  transcript_rule_name = "${local.prefix}-transcripts"
  transcript_rule_arn  = "arn:${local.partition}:events:${local.region}:${local.account_id}:rule/${local.event_source_name}/${local.transcript_rule_name}"
}

resource "aws_cloudwatch_event_rule" "transcripts" {
  count          = var.transcription_genesys_events ? 1 : 0
  name           = local.transcript_rule_name
  description    = "CareConnect: final utterances and session status from Genesys Cloud voice transcription"
  event_bus_name = aws_cloudwatch_event_bus.genesys[0].name
  event_pattern = jsonencode({
    "detail-type" = ["v2.conversations.{id}.transcription"]
    "$or" = [
      { detail = { eventBody = { transcripts = { isFinal = [true] } } } },
      { detail = { eventBody = { status = { status = ["SESSION_ONGOING", "SESSION_ENDED"] } } } },
    ]
  })
}

resource "aws_cloudwatch_event_target" "analyzer" {
  count          = var.transcription_genesys_events ? 1 : 0
  rule           = aws_cloudwatch_event_rule.transcripts[0].name
  event_bus_name = aws_cloudwatch_event_bus.genesys[0].name
  arn            = aws_lambda_function.analyzer.arn
  input_path     = "$.detail.eventBody"

  retry_policy {
    maximum_event_age_in_seconds = 300 # a live-call insight is useless after a few minutes
    maximum_retry_attempts       = 3
  }
  dead_letter_config {
    arn = aws_sqs_queue.dlq.arn
  }
}

resource "aws_lambda_permission" "analyzer_from_rule" {
  count         = var.transcription_genesys_events ? 1 : 0
  statement_id  = "AllowTranscriptionEvents"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.analyzer.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.transcripts[0].arn
}

# These resources had no count before AWS-only mode. The moved blocks keep
# their state addresses, so an existing deployment plans no destroy or create.
moved {
  from = genesyscloud_integration.eventbridge
  to   = genesyscloud_integration.eventbridge[0]
}

moved {
  from = terraform_data.wait_for_event_source
  to   = terraform_data.wait_for_event_source[0]
}

moved {
  from = aws_cloudwatch_event_bus.genesys
  to   = aws_cloudwatch_event_bus.genesys[0]
}

moved {
  from = aws_cloudwatch_event_rule.transcripts
  to   = aws_cloudwatch_event_rule.transcripts[0]
}

moved {
  from = aws_cloudwatch_event_target.analyzer
  to   = aws_cloudwatch_event_target.analyzer[0]
}

moved {
  from = aws_lambda_permission.analyzer_from_rule
  to   = aws_lambda_permission.analyzer_from_rule[0]
}

# ----------------------------------------------------------------- AWS -> modules 07 and 09

resource "aws_cloudwatch_event_bus" "insights" {
  #checkov:skip=CKV_AWS_389:UtteranceAnalyzed and CallEnded carry IDs and scores only (no transcript text); a CMK on the bus is optional hardening.
  name = "${local.prefix}-insights"
}
