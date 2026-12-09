# One function: module 08's write function invokes it when a patient confirms a
# benefits case. No HTTPS endpoint; only principals with lambda:InvokeFunction
# on it (module 08's write role) can call it.

locals {
  package_files = merge(
    { for f in fileset("${path.module}/../src", "servicenow_case/**/*.py") : f => file("${path.module}/../src/${f}") },
    { for f in fileset("${path.module}/../lib", "careconnect_lib/*.py") : f => file("${path.module}/../lib/${f}") },
    { for f in fileset("${path.module}/../schemas", "*.schema.json") : "schemas/${f}" => file("${path.module}/../schemas/${f}") },
  )
}

data "archive_file" "package" {
  type        = "zip"
  output_path = "${local.build}/servicenow_case.zip"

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

resource "aws_iam_role" "case" {
  name               = local.function_name
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "case" {
  #checkov:skip=CKV_AWS_356:Only X-Ray uses "*" (no resource-level permissions); no write action on "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  statement {
    sid       = "ReadTheServiceNowSecret"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.secret_arn]
  }

  dynamic "statement" {
    for_each = length(local.secret_key_arns) > 0 ? [1] : []
    content {
      sid       = "DecryptTheSecretThroughSecretsManager"
      effect    = "Allow"
      actions   = ["kms:Decrypt"]
      resources = local.secret_key_arns
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["secretsmanager.${local.region}.amazonaws.com"]
      }
    }
  }

  statement {
    sid       = "DecryptEnvironment"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.connector.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["lambda.${local.region}.amazonaws.com"]
    }
  }

  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.case.arn}:*"]
  }

  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

resource "aws_iam_role_policy" "case" {
  name   = "servicenow-case"
  role   = aws_iam_role.case.id
  policy = data.aws_iam_policy_document.case.json
}

resource "aws_cloudwatch_log_group" "case" {
  #checkov:skip=CKV_AWS_338:Demo-only. Short retention keeps cost down; logs hold case numbers, IDs and outcomes.
  name              = "/aws/lambda/${local.function_name}"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.connector.arn
}

resource "aws_cloudwatch_log_data_protection_policy" "case" {
  log_group_name  = aws_cloudwatch_log_group.case.name
  policy_document = templatefile("${path.module}/data-protection-policy.json.tftpl", { name = "${local.prefix}-data-protection" })
}

resource "aws_lambda_function" "case" {
  #checkov:skip=CKV_AWS_117:Demo-only. No VPC: the function calls a ServiceNow instance on the internet; a VPC would add NAT cost.
  #checkov:skip=CKV_AWS_272:Code signing is out of scope for a demo blueprint.
  #checkov:skip=CKV_AWS_115:Reserved concurrency can fail in new accounts with low concurrency limits; left unset for a jumpstart.
  #checkov:skip=CKV_AWS_116:Module 08 invokes it synchronously and reports a failure to the patient; there's nothing to retry asynchronously.
  function_name    = local.function_name
  description      = "CareConnect step 3: open a benefits case in ServiceNow (Table API). Demo only."
  role             = aws_iam_role.case.arn
  handler          = "servicenow_case.handler.handler"
  runtime          = "python3.12"
  architectures    = ["arm64"]
  memory_size      = 128
  timeout          = 10 # two Table API calls with a 4-second timeout each
  filename         = data.archive_file.package.output_path
  source_code_hash = data.archive_file.package.output_base64sha256
  kms_key_arn      = aws_kms_key.connector.arn

  environment {
    variables = {
      SERVICENOW_SECRET_ARN = local.secret_arn
      SERVICENOW_TABLE      = var.connectors_servicenow_table
    }
  }

  tracing_config {
    mode = "Active"
  }

  depends_on = [aws_cloudwatch_log_group.case, terraform_data.checks, aws_iam_role_policy.case]
}
