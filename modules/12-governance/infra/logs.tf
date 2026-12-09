# PHI masking in logs: one data protection policy for every CareConnect log
# group. Built from ../policy/data-protection-identifiers.json (the same file
# src/governance/policy.py reads) and published to SSM for other modules.

locals {
  identifier_arns = [
    for id in jsondecode(file("${path.module}/../policy/data-protection-identifiers.json")).identifiers :
    "arn:aws:dataprotection::aws:data-identifier/${id}"
  ]

  data_protection_policy = jsonencode({
    Name        = "careconnect-${var.deployment_name}-data-protection"
    Description = "CareConnect: mask patient identifiers in logs (demo, synthetic data)"
    Version     = "2021-06-01"
    Statement = [
      {
        Sid            = "audit"
        DataIdentifier = local.identifier_arns
        Operation = {
          Audit = {
            FindingsDestination = {
              CloudWatchLogs = { LogGroup = aws_cloudwatch_log_group.findings.name }
            }
          }
        }
      },
      {
        Sid            = "redact"
        DataIdentifier = local.identifier_arns
        Operation      = { Deidentify = { MaskConfig = {} } }
      },
    ]
  })
}

# Where data protection findings go. A policy can't report into the log group
# it protects, so this group is exempt from the policy (tag careconnect:role).
resource "aws_cloudwatch_log_group" "findings" {
  #checkov:skip=CKV_AWS_338:Demo-only. Findings name the log group and identifier type, not the data; 30 days is enough for a demo.
  name              = "${local.log_prefix}/data-protection-findings"
  retention_in_days = var.findings_retention_days
  kms_key_id        = aws_kms_key.governance.arn
  tags              = { "careconnect:role" = "findings" }
}

# A log group with the policy attached, for proving masking works.
resource "aws_cloudwatch_log_group" "canary" {
  #checkov:skip=CKV_AWS_338:Demo-only. Holds only synthetic test events; one day is enough.
  name              = "${local.log_prefix}/canary"
  retention_in_days = 1
  kms_key_id        = aws_kms_key.governance.arn
}

resource "aws_cloudwatch_log_data_protection_policy" "canary" {
  log_group_name  = aws_cloudwatch_log_group.canary.name
  policy_document = local.data_protection_policy
}
