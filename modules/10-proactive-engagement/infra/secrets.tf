# Open messaging only: the webhook signature token (Genesys Cloud signs each
# webhook with it) and the key for the demo inbox page. Generated here and kept
# in Secrets Manager; the functions read them at runtime. Like any generated
# secret, the values are also in this folder's Terraform state: keep it private.

locals {
  use_open_messaging = local.channel == "open_messaging"
  use_voice          = local.channel == "voice"
}

resource "random_password" "webhook_signature" {
  count   = local.use_open_messaging ? 1 : 0
  length  = 48
  special = false
}

resource "random_password" "inbox_key" {
  count   = local.use_open_messaging ? 1 : 0
  length  = 32
  special = false
}

resource "aws_secretsmanager_secret" "webhook_signature" {
  #checkov:skip=CKV2_AWS_57:Demo-only. Rotate by tainting random_password.webhook_signature and applying (the integration is updated in the same run).
  count                   = local.use_open_messaging ? 1 : 0
  name                    = "careconnect/${var.deployment_name}/10-proactive-engagement/webhook-signature"
  description             = "Signature token Genesys Cloud uses to sign open messaging webhooks (module 10)"
  kms_key_id              = aws_kms_key.reminders.arn
  recovery_window_in_days = 0 # demo: tear down cleanly so the name can be reused
}

resource "aws_secretsmanager_secret_version" "webhook_signature" {
  count         = local.use_open_messaging ? 1 : 0
  secret_id     = aws_secretsmanager_secret.webhook_signature[0].id
  secret_string = random_password.webhook_signature[0].result
}

resource "aws_secretsmanager_secret" "inbox_key" {
  #checkov:skip=CKV2_AWS_57:Demo-only. Rotate by tainting random_password.inbox_key and applying.
  count                   = local.use_open_messaging ? 1 : 0
  name                    = "careconnect/${var.deployment_name}/10-proactive-engagement/inbox-key"
  description             = "Key for the module 10 demo inbox page"
  kms_key_id              = aws_kms_key.reminders.arn
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "inbox_key" {
  count         = local.use_open_messaging ? 1 : 0
  secret_id     = aws_secretsmanager_secret.inbox_key[0].id
  secret_string = random_password.inbox_key[0].result
}
