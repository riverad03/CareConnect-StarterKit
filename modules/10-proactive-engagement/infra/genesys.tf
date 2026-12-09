# Genesys Cloud objects for the selected channel. This is where Genesys Cloud
# takes over: AWS hands it a message (open messaging, SMS) or a contact (voice),
# and Genesys Cloud delivers it.

# ----------------------------------------------------------------- open messaging (default)

resource "genesyscloud_conversations_messaging_integrations_open" "inbox" {
  count                                                = local.use_open_messaging ? 1 : 0
  name                                                 = "CareConnect reminders (${var.deployment_name})"
  outbound_notification_webhook_url                    = "${aws_apigatewayv2_api.inbox[0].api_endpoint}/webhook"
  outbound_notification_webhook_signature_secret_token = random_password.webhook_signature[0].result
  depends_on                                           = [aws_apigatewayv2_route.inbox, aws_apigatewayv2_stage.inbox]
}

# ----------------------------------------------------------------- voice (needs outbound PSTN calling in the org)

locals {
  voice_name = "CareConnect reminders (${var.deployment_name})"
  build      = "${path.module}/.build"
}

resource "genesyscloud_routing_wrapupcode" "reminder" {
  count = local.use_voice ? 1 : 0
  name  = "Reminder delivered (${var.deployment_name})"
}

# One contact per reminder. The sender sets the contact ID to the reminder's
# schedule name and deletes the contact after the call (src/reminders/senders.py).
resource "genesyscloud_outbound_contact_list" "reminders" {
  count        = local.use_voice ? 1 : 0
  name         = local.voice_name
  column_names = ["reminder_id", "phone", "message"]
  phone_columns {
    column_name = "phone"
    type        = "cell"
  }
}

resource "local_file" "outbound_flow" {
  count           = local.use_voice ? 1 : 0
  filename        = "${local.build}/reminder-outbound-flow.yaml"
  file_permission = "0644"
  content = templatefile("${path.module}/../flows/reminder-outbound-flow.yaml.tftpl", {
    flow_name         = local.voice_name
    contact_list_name = genesyscloud_outbound_contact_list.reminders[0].name
    wrapup_code_name  = genesyscloud_routing_wrapupcode.reminder[0].name
  })
}

resource "genesyscloud_flow" "outbound" {
  count               = local.use_voice ? 1 : 0
  filepath            = local_file.outbound_flow[0].id != "" ? local_file.outbound_flow[0].filename : ""
  name                = local.voice_name
  type                = "OUTBOUNDCALL"
  update_trigger_hash = sha256(local_file.outbound_flow[0].content)
}

# Live answer and answering machine both go to the flow: a person hears the
# reminder, a voicemail box records it (after the beep).
resource "genesyscloud_outbound_callanalysisresponseset" "reminders" {
  count                  = local.use_voice ? 1 : 0
  name                   = local.voice_name
  beep_detection_enabled = true
  responses {
    callable_person {
      reaction_type = "transfer_flow"
      data          = genesyscloud_flow.outbound[0].id
      name          = local.voice_name
    }
    callable_machine {
      reaction_type = "transfer_flow"
      data          = genesyscloud_flow.outbound[0].id
      name          = local.voice_name
    }
  }
}

data "genesyscloud_telephony_providers_edges_site" "voice" {
  count = local.use_voice ? 1 : 0
  name  = var.reminders_voice_site
}

# Always running with an empty list costs nothing; it dials as soon as a contact is added.
resource "genesyscloud_outbound_campaign" "reminders" {
  count                         = local.use_voice ? 1 : 0
  name                          = local.voice_name
  dialing_mode                  = "agentless"
  contact_list_id               = genesyscloud_outbound_contact_list.reminders[0].id
  call_analysis_response_set_id = genesyscloud_outbound_callanalysisresponseset.reminders[0].id
  site_id                       = data.genesyscloud_telephony_providers_edges_site.voice[0].id
  caller_name                   = var.reminders_caller_id_name
  caller_address                = var.reminders_caller_id_number
  outbound_line_count           = 1
  campaign_status               = "on"
  always_running                = true
  phone_columns {
    column_name = "phone"
  }
}
