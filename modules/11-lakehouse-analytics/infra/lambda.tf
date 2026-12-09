# ----------------------------------------------------------------- ingest
#
# **This is where Genesys Cloud and AWS meet:** the function calls Genesys
# Cloud's analytics API with module 12's OAuth client (read-only), keeps the
# minimum fields, and writes one row per conversation to the data lake.

locals {
  ingest_function_name = "${local.prefix}-ingest"
  package_files = merge(
    { for f in fileset("${path.module}/../src", "ingest/**/*.py") : f => file("${path.module}/../src/${f}") },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => file("${path.module}/../lib/${f}") },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => file("${path.module}/../schemas/${f}") },
  )
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${local.build}/ingest.zip"

  dynamic "source" {
    for_each = local.package_files
    content {
      filename = source.key
      content  = source.value
    }
  }
}

data "aws_iam_policy_document" "lambda_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "ingest" {
  name               = local.ingest_function_name
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "ingest" {
  #checkov:skip=CKV_AWS_356:Only X-Ray uses "*" (no resource-level permissions); no write action on "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  statement {
    sid       = "ReadTheGenesysSecret"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.credentials_arn]
  }

  statement {
    sid       = "DecryptTheGenesysSecretThroughSecretsManager"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [local.credentials_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com"]
    }
  }

  statement {
    sid       = "WriteCuratedRowsOnly"
    effect    = "Allow"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.lake.arn}/curated/*"]
  }

  statement {
    sid       = "UseTheModuleKeyThroughS3AndLambda"
    effect    = "Allow"
    actions   = ["kms:GenerateDataKey", "kms:Decrypt"]
    resources = [aws_kms_key.lake.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${local.region}.amazonaws.com", "lambda.${local.region}.amazonaws.com"]
    }
  }

  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.ingest.arn}:*"]
  }

  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

resource "aws_iam_role_policy" "ingest" {
  name   = "lake-ingest"
  role   = aws_iam_role.ingest.id
  policy = data.aws_iam_policy_document.ingest.json
}

resource "aws_cloudwatch_log_group" "ingest" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold counts and windows only.
  name              = "/aws/lambda/${local.ingest_function_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.lake.arn
}

resource "aws_lambda_function" "ingest" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function reaches the Genesys Cloud API; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:Demo-only. The scheduler retries twice; the next run's overlapping window covers anything still missed.
  function_name    = local.ingest_function_name
  description      = "CareConnect step 8: land Genesys Cloud conversation facts in the data lake (minimum fields)"
  role             = aws_iam_role.ingest.arn
  handler          = "ingest.handler.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 256
  timeout          = 300 # the details job can take a few minutes for a busy window
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.lake.arn

  environment {
    variables = {
      LAKE_BUCKET        = aws_s3_bucket.lake.id
      LAKE_KMS_KEY_ARN   = aws_kms_key.lake.arn
      INSIGHTS_SOURCE    = var.insights_source
      LOOKBACK_HOURS     = tostring(var.insights_lookback_hours)
      GENESYS_REGION     = var.genesys_region
      GENESYS_SECRET_ARN = local.credentials_arn
      CARECONNECT_MODULE = local.module
    }
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.ingest, terraform_data.checks, aws_iam_role_policy.ingest]
}
