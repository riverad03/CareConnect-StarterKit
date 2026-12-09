# ----------------------------------------------------------------- partner event bus
#
# Genesys Cloud creates the partner event source a few seconds after the
# integration is enabled. Wait for it, then associate a bus with the same name.

resource "terraform_data" "wait_for_event_source" {
  triggers_replace = [genesyscloud_integration.eventbridge.id]

  provisioner "local-exec" {
    interpreter = ["bash", "-c"]
    environment = { SOURCE_NAME = local.event_source_name, AWS_REGION = local.region }
    # Polls for up to 3 minutes. Requires the AWS CLI (a module prerequisite).
    command = <<-EOT
      for i in $(seq 1 36); do
        state=$(aws events describe-event-source --name "$SOURCE_NAME" --region "$AWS_REGION" --query State --output text 2>/dev/null)
        if [ "$state" = "PENDING" ] || [ "$state" = "ACTIVE" ]; then echo "partner event source is $state"; exit 0; fi
        sleep 5
      done
      echo "partner event source $SOURCE_NAME didn't appear; check the integration in Genesys Cloud" >&2
      exit 1
    EOT
  }
}

resource "aws_cloudwatch_event_bus" "genesys" {
  #checkov:skip=CKV_AWS_389:Partner event bus. Events are trimmed by the rule before they reach the function; a CMK on the bus is optional hardening.
  name              = local.event_source_name
  event_source_name = local.event_source_name
  depends_on        = [terraform_data.wait_for_event_source]
}

# ----------------------------------------------------------------- filter and trim
#
# The rule does two jobs before any code runs:
#   1. Filter: only after-call-work events whose wrap-up code is a CareConnect
#      code with something to do. Every other wrap-up in the org is dropped here.
#   2. Trim: the input transformer builds a new, small event with five fields.
#      Wrap-up notes, phone numbers (ani, dnis), addresses, queue and user never
#      reach the function, so they can't end up in its logs or tables.

locals {
  # The pattern and transformer live in acw-rule.json so tests/test_rule.py can
  # check them against sample events without deploying anything.
  acw_rule = jsondecode(file("${path.module}/acw-rule.json"))
  acw_pattern = merge(local.acw_rule.pattern, {
    detail = { eventBody = { wrapupCode = local.matched_code_ids } }
  })
  acw_input_paths = local.acw_rule.input_paths
  # EventBridge quotes string values itself; eventTime is a number.
  acw_input_template = local.acw_rule.input_template
}

resource "aws_cloudwatch_event_rule" "acw" {
  name           = "${local.prefix}-acw"
  description    = "CareConnect wrap-ups with follow-up work"
  event_bus_name = aws_cloudwatch_event_bus.genesys.name
  event_pattern  = jsonencode(local.acw_pattern)
}

resource "aws_cloudwatch_event_target" "followup" {
  rule           = aws_cloudwatch_event_rule.acw.name
  event_bus_name = aws_cloudwatch_event_bus.genesys.name
  target_id      = "followup"
  arn            = aws_lambda_function.followup.arn

  input_transformer {
    input_paths    = local.acw_input_paths
    input_template = local.acw_input_template
  }

  # EventBridge retries only *delivery* failures (throttling, Lambda
  # unavailable). Function errors are retried by Lambda (lambda.tf).
  # Both paths end in the same dead-letter queue.
  retry_policy {
    maximum_event_age_in_seconds = 86400
    maximum_retry_attempts       = 185
  }

  dead_letter_config {
    arn = aws_sqs_queue.dlq.arn
  }
}

resource "aws_lambda_permission" "eventbridge" {
  statement_id  = "AllowEventBridgeRule"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.followup.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.acw.arn
}

# ----------------------------------------------------------------- CareConnect bus (hand-off to module 10)
#
# The function publishes FollowUpPlanned here (schemas/followup_planned.schema.json).
# There's no rule in Slice 1; module 10 adds one to schedule reminders.

resource "aws_cloudwatch_event_bus" "followup" {
  #checkov:skip=CKV_AWS_389:FollowUpPlanned carries IDs and times only (no patient data); a CMK on the bus is optional hardening.
  name = "${local.prefix}-followup"
}
