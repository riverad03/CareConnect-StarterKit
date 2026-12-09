# Package src/ehr, the vendored helpers in lib/ and the payload schemas into
# one zip. No build step and no pip: boto3 comes from the Lambda runtime.

locals {
  package_files = merge(
    { for f in fileset("${path.module}/../src", "ehr/**/*.py") : f => "${path.module}/../src/${f}" },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => "${path.module}/../lib/${f}" },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => "${path.module}/../schemas/${f}" },
  )

  functions = {
    read = {
      handler     = "ehr.handler.read_handler"
      description = "CareConnect EHR reads: verification, patient context, medications, slots"
      role        = aws_iam_role.read.arn
    }
    write = {
      handler     = "ehr.handler.write_handler"
      description = "CareConnect EHR two-step writes: prepare and confirm changes"
      role        = aws_iam_role.write.arn
    }
    # Invoked directly by module 10 (reminders), never by Genesys Cloud.
    followup = {
      handler     = "ehr.handler.followup_handler"
      description = "CareConnect EHR follow-up grants for reminders (AWS callers only)"
      role        = aws_iam_role.followup.arn
    }
  }
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${path.module}/.build/ehr.zip"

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
  for_each          = local.functions
  name              = "/aws/lambda/${local.prefix}-ehr-${each.key}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.ehr.arn
}

resource "aws_lambda_function" "fn" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the functions reach only DynamoDB, and a VPC would add NAT or endpoint cost.
  #checkov:skip=CKV_AWS_116:Genesys invokes these synchronously, so a dead-letter queue (async only) wouldn't apply.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  for_each = local.functions

  function_name = "${local.prefix}-ehr-${each.key}"
  description   = each.value.description
  role          = each.value.role
  handler       = each.value.handler
  runtime       = "python3.12"
  architectures = ["arm64"]
  memory_size   = 256
  # Genesys Cloud allows Lambda data actions up to 20 seconds. FHIR backends make
  # HTTPS calls (3 s timeout, one retry), so they get more headroom.
  # With the ServiceNow connector on, the write function waits for it (up to 10 s).
  timeout          = (each.key == "write" && local.case_sink_function_arn != null) ? 15 : (var.ehr_backend == "dynamodb" ? 5 : 10)
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.ehr.arn

  environment {
    variables = merge(
      {
        EHR_TABLE   = aws_dynamodb_table.ehr.name
        EHR_CONFIG  = local.ehr_config
        EHR_BACKEND = var.ehr_backend
      },
      # FHIR backends (healthlake.tf): where records live, and the ID prefix on shared servers.
      local.fhir_base_url == null ? {} : { FHIR_BASE_URL = local.fhir_base_url, FHIR_ID_PREFIX = local.fhir_id_prefix },
      local.fhir_credentials_arn == null ? {} : { FHIR_CREDENTIALS_ARN = local.fhir_credentials_arn },
      # web_services transport: the function checks this secret's value against
      # the key Genesys Cloud sends. The value itself never goes in the environment.
      var.genesys_transport == "web_services" ? { EHR_API_KEY_SECRET_ARN = aws_secretsmanager_secret.api_key[0].arn } : {},
      # ServiceNow connector on: the write function opens benefits cases through it.
      each.key == "write" && local.case_sink_function_arn != null ? { CASE_SINK_FUNCTION = local.case_sink_function_arn } : {},
    )
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.fn]
}
