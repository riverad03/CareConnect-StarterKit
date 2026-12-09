# The instance URL, user and password, as JSON:
#   {"instance_url": "https://<instance>.service-now.com", "username": "...", "password": "..."}
# Terraform never sees the value: it creates an empty secret (or uses yours),
# and you put the value with the AWS CLI (see the README).

data "aws_secretsmanager_secret" "existing" {
  count = local.use_existing_secret ? 1 : 0
  name  = var.connectors_servicenow_credentials_secret_name
}

resource "aws_secretsmanager_secret" "credentials" {
  #checkov:skip=CKV2_AWS_57:Demo-only. A developer instance's password is rotated by the builder in ServiceNow.
  count                   = local.use_existing_secret ? 0 : 1
  name                    = "careconnect/${var.deployment_name}/servicenow"
  description             = "CareConnect ${var.deployment_name}: ServiceNow instance URL, user and password for the benefits case connector. Fill in after apply."
  kms_key_id              = aws_kms_key.connector.arn
  recovery_window_in_days = 0 # demo-only: teardown removes it immediately
  depends_on              = [terraform_data.checks]
}
