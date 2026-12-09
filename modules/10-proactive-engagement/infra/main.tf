data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module     = "10-proactive-engagement"
  prefix     = "careconnect-${var.deployment_name}-10"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region
  channel    = var.channels_reminder

  # ------------------------------------------------------------ other modules' outputs (SSM)
  # The data source marks every value sensitive. These are String parameters
  # holding names, ARNs and a policy document, never secrets.
  governance_path = "/careconnect/${var.deployment_name}/12-governance"
  ehr_path        = "/careconnect/${var.deployment_name}/08-ehr-data"
  events_path     = "/careconnect/${var.deployment_name}/02-event-streaming"
  governance      = zipmap(data.aws_ssm_parameters_by_path.governance.names, nonsensitive(data.aws_ssm_parameters_by_path.governance.values))
  ehr             = zipmap(data.aws_ssm_parameters_by_path.ehr.names, nonsensitive(data.aws_ssm_parameters_by_path.ehr.values))
  events          = zipmap(data.aws_ssm_parameters_by_path.events.names, nonsensitive(data.aws_ssm_parameters_by_path.events.values))

  credentials_arn       = var.genesys_secret_arn != null ? var.genesys_secret_arn : lookup(local.governance, "${local.governance_path}/genesys_secret_arn", "")
  credentials_key_arn   = var.genesys_secret_kms_key_arn != null ? var.genesys_secret_kms_key_arn : lookup(local.governance, "${local.governance_path}/kms_key_arn", "")
  followup_function_arn = var.followup_function_arn != null ? var.followup_function_arn : lookup(local.ehr, "${local.ehr_path}/followup_function_arn", "")
  followup_bus_name     = var.followup_bus_name != null ? var.followup_bus_name : lookup(local.events, "${local.events_path}/followup_bus_name", "")

  inbox_address = "careconnect-${var.deployment_name}-inbox"

  # Everything the planner and sender know, as one JSON environment variable.
  # IDs, ARNs and scenario text only. The OAuth secret is read at runtime.
  reminders_config = jsonencode({
    deployment                    = var.deployment_name
    channel                       = local.channel
    templates                     = var.templates
    contact_hours                 = var.contact_hours
    demo_delay_minutes            = var.reminders_demo_delay_minutes
    demo_recipient                = var.reminders_demo_recipient # demo only: the presenter's own number
    schedule_group                = aws_scheduler_schedule_group.reminders.name
    sender_function_arn           = "arn:${local.partition}:lambda:${local.region}:${local.account_id}:function:${local.prefix}-sender"
    scheduler_role_arn            = aws_iam_role.scheduler.arn
    dead_letter_queue_arn         = aws_sqs_queue.dlq.arn
    kms_key_arn                   = aws_kms_key.reminders.arn
    followup_function             = local.followup_function_arn
    genesys_region                = var.genesys_region
    genesys_credentials           = local.credentials_arn
    open_messaging_integration_id = try(genesyscloud_conversations_messaging_integrations_open.inbox[0].id, null)
    inbox_address                 = local.inbox_address
    voice_contact_list_id         = try(genesyscloud_outbound_contact_list.reminders[0].id, null)
    sms_from_number               = var.reminders_sms_from_number
  })
}

data "aws_ssm_parameters_by_path" "governance" {
  path = local.governance_path
}

data "aws_ssm_parameters_by_path" "ehr" {
  path = local.ehr_path
}

data "aws_ssm_parameters_by_path" "events" {
  path = local.events_path
}

resource "terraform_data" "checks" {
  input = local.account_id

  lifecycle {
    precondition {
      condition     = var.aws_account_id == null || var.aws_account_id == local.account_id
      error_message = "Your AWS credentials point at a different account than aws_account_id."
    }
    precondition {
      condition     = local.credentials_arn != "" && local.credentials_key_arn != ""
      error_message = "Module 12's Genesys OAuth secret wasn't found. Deploy 12-governance first (same deployment name), or set genesys_secret_arn and genesys_secret_kms_key_arn."
    }
    precondition {
      condition     = local.followup_function_arn != ""
      error_message = "Module 08's follow-up function wasn't found. Deploy 08-ehr-data first, or set followup_function_arn."
    }
    precondition {
      condition     = local.followup_bus_name != ""
      error_message = "Module 02's follow-up bus wasn't found. Deploy 02-event-streaming first, or set followup_bus_name."
    }
    precondition {
      condition     = local.channel != "voice" || var.reminders_caller_id_number != null
      error_message = "The voice channel needs reminders.caller_id_number (an org phone number)."
    }
    precondition {
      condition     = local.channel != "sms" || var.reminders_sms_from_number != null
      error_message = "The sms channel needs reminders.sms_from_number (an org SMS number)."
    }
  }
}
