# ----------------------------------------------------------------- Genesys Cloud -> AWS (lambda transport only)
#
# With genesys_transport = "lambda", Genesys Cloud assumes this role from its
# own AWS account, presenting your org ID as the external ID, and can then do
# exactly one thing: invoke this module's EHR functions. The default
# web_services transport doesn't use it (see api.tf).

locals {
  use_lambda_transport = var.genesys_transport == "lambda"
}

data "aws_iam_policy_document" "genesys_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "AWS"
      identifiers = ["arn:${local.partition}:iam::${var.genesys_aws_account_id}:root"]
    }
    condition {
      test     = "StringEquals"
      variable = "sts:ExternalId"
      values   = [var.genesys_org_id]
    }
  }
}

resource "aws_iam_role" "genesys_invoke" {
  count              = local.use_lambda_transport ? 1 : 0
  name               = "${local.prefix}-genesys-invoke"
  description        = "Assumed by Genesys Cloud (org ${var.genesys_org_id}) to invoke the CareConnect EHR functions"
  assume_role_policy = data.aws_iam_policy_document.genesys_trust.json
}

data "aws_iam_policy_document" "genesys_invoke" {
  statement {
    effect  = "Allow"
    actions = ["lambda:InvokeFunction"]
    # The write function is invokable only when write operations are enabled.
    resources = concat(
      [aws_lambda_function.fn["read"].arn],
      local.writes_enabled ? [aws_lambda_function.fn["write"].arn] : [],
    )
  }
}

resource "aws_iam_role_policy" "genesys_invoke" {
  count  = local.use_lambda_transport ? 1 : 0
  name   = "invoke-ehr"
  role   = aws_iam_role.genesys_invoke[0].id
  policy = data.aws_iam_policy_document.genesys_invoke.json
}

# ----------------------------------------------------------------- Lambda execution roles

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

resource "aws_iam_role" "read" {
  name               = "${local.prefix}-ehr-read"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

resource "aws_iam_role" "write" {
  name               = "${local.prefix}-ehr-write"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

locals {
  kms_via_dynamodb   = "dynamodb.${local.region}.amazonaws.com"
  kms_via_healthlake = "healthlake.${local.region}.amazonaws.com"
}

# ----------------------------------------------------------------- FHIR backends (Slice 2)
#
# HealthLake: read by ID and search for both functions; update (PUT with a
# client ID) for the write function only. The data store is encrypted with
# this module's key, so callers also need the key through HealthLake.
# External FHIR: read the optional bearer token secret.

data "aws_iam_policy_document" "fhir_read" {
  dynamic "statement" {
    for_each = local.use_healthlake ? [1] : []
    content {
      sid       = "ReadHealthLake"
      effect    = "Allow"
      actions   = ["healthlake:ReadResource", "healthlake:SearchWithGet"]
      resources = [awscc_healthlake_fhir_datastore.ehr[0].datastore_arn]
    }
  }

  dynamic "statement" {
    for_each = local.use_healthlake ? [1] : []
    content {
      sid       = "DecryptThroughHealthLake"
      effect    = "Allow"
      actions   = ["kms:Decrypt", "kms:DescribeKey"]
      resources = [aws_kms_key.ehr.arn]
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = [local.kms_via_healthlake]
      }
    }
  }

  dynamic "statement" {
    for_each = local.fhir_credentials_arn == null ? [] : [1]
    content {
      sid       = "ReadFhirToken"
      effect    = "Allow"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [local.fhir_credentials_arn]
    }
  }
}

data "aws_iam_policy_document" "fhir_write" {
  source_policy_documents = [data.aws_iam_policy_document.fhir_read.json]

  dynamic "statement" {
    for_each = local.use_healthlake ? [1] : []
    content {
      sid       = "WriteHealthLake"
      effect    = "Allow"
      actions   = ["healthlake:UpdateResource"]
      resources = [awscc_healthlake_fhir_datastore.ehr[0].datastore_arn]
    }
  }

  dynamic "statement" {
    for_each = local.use_healthlake ? [1] : []
    content {
      sid       = "EncryptThroughHealthLake"
      effect    = "Allow"
      actions   = ["kms:GenerateDataKey"]
      resources = [aws_kms_key.ehr.arn]
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = [local.kms_via_healthlake]
      }
    }
  }
}

locals {
  # A public external server with no token needs no AWS permissions at all.
  fhir_needs_policy = local.use_healthlake || local.fhir_credentials_arn != null
}

resource "aws_iam_role_policy" "fhir_read" {
  count  = local.fhir_needs_policy ? 1 : 0
  name   = "ehr-fhir-read"
  role   = aws_iam_role.read.id
  policy = data.aws_iam_policy_document.fhir_read.json
}

resource "aws_iam_role_policy" "fhir_write" {
  count  = local.fhir_needs_policy ? 1 : 0
  name   = "ehr-fhir-write"
  role   = aws_iam_role.write.id
  policy = data.aws_iam_policy_document.fhir_write.json
}

data "aws_iam_policy_document" "read" {
  statement {
    sid       = "ReadRecords"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:Query"]
    resources = [aws_dynamodb_table.ehr.arn]
  }

  # The read function writes two kinds of item: verification sessions and the opaque subject index (module 04).
  statement {
    sid       = "CreateSessionsAndSubjectIndexOnly"
    effect    = "Allow"
    actions   = ["dynamodb:PutItem"]
    resources = [aws_dynamodb_table.ehr.arn]
    condition {
      test     = "ForAllValues:StringLike"
      variable = "dynamodb:LeadingKeys"
      values   = ["SESSION#*", "SUBJECT#*"]
    }
  }

  statement {
    sid       = "UseKeyThroughDynamoDB"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.ehr.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = [local.kms_via_dynamodb]
    }
  }

  statement {
    sid       = "DecryptEnvironment"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.ehr.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["lambda.${local.region}.amazonaws.com"]
    }
  }

  dynamic "statement" {
    for_each = local.use_lambda_transport ? [] : [1]
    content {
      sid       = "ReadApiKey"
      effect    = "Allow"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [aws_secretsmanager_secret.api_key[0].arn]
    }
  }

  dynamic "statement" {
    for_each = local.use_lambda_transport ? [] : [1]
    content {
      sid       = "DecryptApiKey"
      effect    = "Allow"
      actions   = ["kms:Decrypt"]
      resources = [aws_kms_key.ehr.arn]
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["secretsmanager.${local.region}.amazonaws.com"]
      }
    }
  }

  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.fn["read"].arn}:*"]
  }

  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

data "aws_iam_policy_document" "write" {
  statement {
    sid    = "TwoStepChanges"
    effect = "Allow"
    actions = [
      "dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:DeleteItem", "dynamodb:ConditionCheckItem",
    ]
    resources = [aws_dynamodb_table.ehr.arn]
  }

  statement {
    sid       = "UseKeyThroughDynamoDB"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.ehr.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = [local.kms_via_dynamodb]
    }
  }

  statement {
    sid       = "DecryptEnvironment"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.ehr.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["lambda.${local.region}.amazonaws.com"]
    }
  }

  dynamic "statement" {
    for_each = local.use_lambda_transport ? [] : [1]
    content {
      sid       = "ReadApiKey"
      effect    = "Allow"
      actions   = ["secretsmanager:GetSecretValue"]
      resources = [aws_secretsmanager_secret.api_key[0].arn]
    }
  }

  dynamic "statement" {
    for_each = local.use_lambda_transport ? [] : [1]
    content {
      sid       = "DecryptApiKey"
      effect    = "Allow"
      actions   = ["kms:Decrypt"]
      resources = [aws_kms_key.ehr.arn]
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["secretsmanager.${local.region}.amazonaws.com"]
      }
    }
  }

  # ServiceNow connector on: open benefits cases through its function, and nothing else.
  dynamic "statement" {
    for_each = local.case_sink_function_arn == null ? [] : [1]
    content {
      sid       = "OpenCasesThroughConnector"
      effect    = "Allow"
      actions   = ["lambda:InvokeFunction"]
      resources = [local.case_sink_function_arn]
    }
  }

  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.fn["write"].arn}:*"]
  }

  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

# ----------------------------------------------------------------- follow-up function (module 10)
#
# Reads sessions, grants and the Patient record, and writes one kind of item:
# follow-up grants. Nothing in Genesys Cloud can invoke it; module 10 gets
# lambda:InvokeFunction on it in its own role.

resource "aws_iam_role" "followup" {
  name               = "${local.prefix}-ehr-followup"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

data "aws_iam_policy_document" "followup" {
  statement {
    sid       = "ReadSessionsGrantsAndPatients"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem"]
    resources = [aws_dynamodb_table.ehr.arn]
  }

  statement {
    sid       = "CreateGrantsOnly"
    effect    = "Allow"
    actions   = ["dynamodb:PutItem"]
    resources = [aws_dynamodb_table.ehr.arn]
    condition {
      test     = "ForAllValues:StringLike"
      variable = "dynamodb:LeadingKeys"
      values   = ["GRANT#*"]
    }
  }

  statement {
    sid       = "UseKeyThroughDynamoDB"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.ehr.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = [local.kms_via_dynamodb]
    }
  }

  statement {
    sid       = "DecryptEnvironment"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.ehr.arn]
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
    resources = ["${aws_cloudwatch_log_group.fn["followup"].arn}:*"]
  }

  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
}

resource "aws_iam_role_policy" "followup" {
  name   = "ehr-followup"
  role   = aws_iam_role.followup.id
  policy = data.aws_iam_policy_document.followup.json
}

# On FHIR backends the Patient record lives in the FHIR store.
resource "aws_iam_role_policy" "fhir_followup" {
  count  = local.fhir_needs_policy ? 1 : 0
  name   = "ehr-fhir-read"
  role   = aws_iam_role.followup.id
  policy = data.aws_iam_policy_document.fhir_read.json
}

resource "aws_iam_role_policy" "read" {
  name   = "ehr-read"
  role   = aws_iam_role.read.id
  policy = data.aws_iam_policy_document.read.json
}

resource "aws_iam_role_policy" "write" {
  name   = "ehr-write"
  role   = aws_iam_role.write.id
  policy = data.aws_iam_policy_document.write.json
}
