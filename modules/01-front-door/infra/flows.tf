# Render the Architect flow templates with scenario values, then upload them.
# Genesys Cloud processes the Archy YAML server-side, so builders don't need
# Archy installed to deploy. The bot flow publishes first: the inbound message
# flow calls its latest published version.

resource "local_file" "bot_flow" {
  filename        = "${local.build}/front-door-bot-flow.yaml"
  file_permission = "0644"
  # This is where Genesys Cloud and AWS meet: the bot flow's "Verify with the EHR"
  # step calls module 08's data actions (data_action_category and data_actions
  # below), which run the EHR functions in AWS; only the result comes back.
  content = templatefile("${path.module}/../flows/bot-flow.yaml.tftpl", {
    flow_name            = local.bot_flow_name
    description          = "CareConnect ${var.deployment_name} front door: detect intent, verify the patient against the EHR, choose the queue. Synthetic data; demo only."
    intents              = var.intents
    procedure_slot       = local.procedure_slot
    procedure_items      = local.procedure_items
    fallback_intent      = var.fallback_intent
    prompts              = var.prompts
    verification         = local.verification
    all_factors          = local.all_factors
    queues               = local.queue_names
    unverified_route_to  = var.unverified_route_to
    data_action_category = local.ehr.category
    data_actions         = local.ehr.names
  })
}

# The Genesys provider reads the flow file while planning. On a fresh deploy
# the rendered file doesn't exist yet, so the path is tied to local_file's id,
# which stays unknown until the file is written. That lets one `terraform apply`
# render and upload in the same run.
resource "genesyscloud_flow" "bot" {
  filepath            = local_file.bot_flow.id != "" ? local_file.bot_flow.filename : ""
  name                = local.bot_flow_name
  type                = "DIGITALBOT"
  update_trigger_hash = sha256("${local_file.bot_flow.content}${local.ehr_action_ids}")
  depends_on          = [terraform_data.checks]
}

resource "local_file" "inbound_flow" {
  filename        = "${local.build}/front-door-inbound-message-flow.yaml"
  file_permission = "0644"
  content = templatefile("${path.module}/../flows/inbound-message-flow.yaml.tftpl", {
    flow_name          = local.inbound_flow_name
    description        = "CareConnect ${var.deployment_name} front door: run the bot, attach careconnect.* participant data, transfer. Demo only."
    bot_flow_name      = local.bot_flow_name
    fallback_intent_id = var.fallback_intent.id
    default_queue      = local.queue_names[var.unverified_route_to]
    self_service       = local.self_service
    red_flag           = local.red_flag
    before_assistant   = lookup(var.prompts, "before_assistant", "")
  })
}

# A red flag in the first message goes straight to a person, before verification
# and before self-service (healthcare rule: always escalate on triage criteria).
locals {
  red_flag = length(var.red_flags) > 0 && var.red_flag_routing != null ? {
    phrases     = var.red_flags
    queue       = local.queue_names[var.red_flag_routing.route_to]
    intent      = var.red_flag_routing.intent
    reason_code = var.red_flag_routing.reason_code
    message     = var.prompts["red_flag_handoff"]
  } : null
}

resource "genesyscloud_flow" "inbound" {
  filepath            = local_file.inbound_flow.id != "" ? local_file.inbound_flow.filename : ""
  name                = local.inbound_flow_name
  type                = "INBOUNDSHORTMESSAGE"
  update_trigger_hash = sha256(local_file.inbound_flow.content)
  # The bot flow must be published, and the queues must exist, before this validates.
  depends_on = [genesyscloud_flow.bot, genesyscloud_routing_queue.queue]
}
locals {
  # Does any intent read a procedure from the message? Then the bot flow gets a list entity built from the pack.
  procedure_slot = anytrue([for i in var.intents : length(i.procedure_templates) > 0])
  # Each procedure's matchable names: its label and the pack's synonyms. The ID is the entity's value.
  procedure_items = [for p in var.procedures : { id = p.id, terms = distinct(concat([p.label], p.synonyms)) }]
}
