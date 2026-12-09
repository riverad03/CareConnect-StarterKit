# The queues the front door routes to. Names come from the scenario pack and
# carry the deployment name.

data "genesyscloud_user" "agent" {
  count = var.frontdoor_agent_email == null ? 0 : 1
  email = var.frontdoor_agent_email
}

# Wrap-up codes record the outcome of each conversation. Module 02 reacts to
# them (journey step 7), so their IDs are published to SSM. Names carry the
# deployment, like the queues.
resource "genesyscloud_routing_wrapupcode" "code" {
  for_each = var.wrap_up_codes

  name        = "${each.value.name} (${var.deployment_name})"
  description = "CareConnect ${var.deployment_name} outcome code (${each.key}). Demo only."
}

resource "genesyscloud_routing_queue" "queue" {
  for_each = local.queue_names

  name                     = each.value
  description              = "CareConnect ${var.deployment_name}: ${lookup({ for q in var.queues : q.id => q.purpose }, each.key, "")}. Demo only."
  enable_manual_assignment = true

  # Agents must pick a wrap-up code, so every answered conversation produces
  # an after-call-work event (module 02 listens for it).
  wrapup_codes      = [for c in genesyscloud_routing_wrapupcode.code : c.id]
  acw_wrapup_prompt = length(var.wrap_up_codes) > 0 ? "MANDATORY" : "OPTIONAL"

  # Voice transcription for these queues (step 5, module 06). The org setting
  # must allow queue-level transcription; see module 06's README.
  enable_transcription = var.frontdoor_enable_transcription

  dynamic "members" {
    for_each = data.genesyscloud_user.agent
    content {
      user_id = members.value.id
    }
  }
}
