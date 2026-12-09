# Package src/reminders, the vendored helpers in lib/ and the payload schemas
# into one zip shared by three functions. No build step and no pip.

locals {
  package_files = merge(
    { for f in fileset("${path.module}/../src", "reminders/**/*.py") : f => "${path.module}/../src/${f}" },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => "${path.module}/../lib/${f}" },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => "${path.module}/../schemas/${f}" },
  )

  base_environment = {
    REMINDERS_TABLE  = aws_dynamodb_table.reminders.name
    REMINDERS_CONFIG = local.reminders_config # IDs and scenario values only; secrets are read at runtime
  }

  functions = merge(
    {
      planner = {
        handler     = "reminders.planner.handler"
        description = "CareConnect step 7: schedule reminders from FollowUpPlanned"
        role        = aws_iam_role.planner.arn
        environment = local.base_environment
      }
      sender = {
        handler     = "reminders.sender.handler"
        description = "CareConnect step 7: send a due reminder through Genesys Cloud"
        role        = aws_iam_role.sender.arn
        environment = local.base_environment
      }
    },
  )
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${path.module}/.build/reminders.zip"

  dynamic "source" {
    for_each = local.package_files
    content {
      filename = source.key
      content  = file(source.value)
    }
  }
}

resource "aws_cloudwatch_log_group" "fn" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold no patient data.
  for_each          = toset(["planner", "sender", "inbox"])
  name              = "/aws/lambda/${local.prefix}-${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.reminders.arn
}

resource "aws_lambda_function" "fn" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the functions reach AWS APIs and the Genesys Cloud API; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:Dead-letter handling is on the event sources: the EventBridge target and the schedules have their own DLQ.
  for_each = local.functions

  function_name    = "${local.prefix}-${each.key}"
  description      = each.value.description
  role             = each.value.role
  handler          = each.value.handler
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 30
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.reminders.arn

  environment {
    variables = each.value.environment
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.fn, terraform_data.checks]
}

# Open messaging only. A separate resource from the other two: the Genesys
# integration needs this function's API first, and the other functions need
# the integration's ID.
resource "aws_lambda_function" "inbox" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches DynamoDB and Secrets Manager; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; API Gateway throttles instead.
  #checkov:skip=CKV_AWS_116:Invoked synchronously by API Gateway; a dead-letter queue (async only) wouldn't apply.
  count = local.use_open_messaging ? 1 : 0

  function_name    = "${local.prefix}-inbox"
  description      = "CareConnect step 7: open messaging webhook and demo inbox"
  role             = aws_iam_role.inbox[0].arn
  handler          = "reminders.inbox.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 10
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.reminders.arn

  environment {
    variables = {
      REMINDERS_TABLE = aws_dynamodb_table.reminders.name
      INBOX_CONFIG = jsonencode({
        genesys_org_id       = var.genesys_org_id
        inbox_address        = local.inbox_address
        signature_secret_arn = aws_secretsmanager_secret.webhook_signature[0].arn
        page_key_secret_arn  = aws_secretsmanager_secret.inbox_key[0].arn
      })
    }
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.fn, terraform_data.checks]
}

# The planner is invoked asynchronously by EventBridge: retry twice, then the
# event goes to the dead-letter queue.
resource "aws_lambda_function_event_invoke_config" "planner" {
  function_name                = aws_lambda_function.fn["planner"].function_name
  maximum_retry_attempts       = 2
  maximum_event_age_in_seconds = 3600
  destination_config {
    on_failure {
      destination = aws_sqs_queue.dlq.arn
    }
  }
}
