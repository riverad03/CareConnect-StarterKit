# ----------------------------------------------------------------- voice front door
#
# Created only when frontdoor.voice.number is set: an inbound call flow, a voice
# bot flow and a call route for the number. The bot detects the intent by speech
# and checks for red flags; the call flow verifies the caller by keypad and
# transfers to the intent's queue (symptom reports and red flags go to the Nurse
# Line). It gives step 5 (module 06, live listen and assist) a real call to a nurse.

locals {
  voice_enabled       = var.frontdoor_voice_number != null
  voice_flow_name     = "CareConnect Front Door voice (${var.deployment_name})"
  voice_bot_flow_name = "CareConnect Front Door Voice Bot (${var.deployment_name})"
  voice_queue_name    = lookup(local.queue_names, var.frontdoor_voice_route_to, "")
}

# Demo only: borrow the number from another call route, and give it back on destroy.
# The script uses the same GENESYSCLOUD_* credentials as the provider.
resource "terraform_data" "borrowed_number" {
  count = local.voice_enabled && var.frontdoor_voice_borrow_from_route != null ? 1 : 0
  input = {
    number = var.frontdoor_voice_number
    route  = var.frontdoor_voice_borrow_from_route
    script = abspath("${path.module}/../src/frontdoor_tools/borrow_number.py")
  }

  provisioner "local-exec" {
    command = "python3 \"${self.input.script}\" take --route \"${self.input.route}\" --number \"${self.input.number}\""
  }

  provisioner "local-exec" {
    when    = destroy
    command = "python3 \"${self.input.script}\" restore --route \"${self.input.route}\" --number \"${self.input.number}\""
  }
}

# ----------------------------------------------------------------- keypad verification
#
# Voice callers key in module 08's voice profile factors (speech recognition is
# unreliable for names). How each factor is keyed, and how the digits become
# module 08's input format. Only factors listed here can be keyed.
locals {
  voice_prompts = ["voice_greeting", "voice_ask_intent", "voice_not_understood", "voice_transfer_failed",
  "voice_confirm_red_flag", "voice_red_flag_handoff", "voice_retry_keys"]
  keypad_formats = {
    # MMDDYYYY on the keypad -> YYYY-MM-DD for module 08.
    birth_date  = { digits = 8, expression = "Substring(Flow.k_birth_date, 4, 4) + \"-\" + Substring(Flow.k_birth_date, 0, 2) + \"-\" + Substring(Flow.k_birth_date, 2, 2)" }
    postal_code = { digits = 5, expression = "Flow.k_postal_code" }
    phone       = { digits = 10, expression = "Flow.k_phone" }
  }
  voice_profile_factors = local.voice_enabled && var.voice != null ? var.verification_profiles[var.voice.verification_profile].primary_factors : []
  keypad = [for f in local.voice_profile_factors : {
    factor     = f
    digits     = local.keypad_formats[f].digits
    expression = local.keypad_formats[f].expression
    prompt     = var.prompts["voice_ask_${f}"]
  }]
}

# The voice front door bot: what the caller needs, by speech, and red flags.
resource "local_file" "voice_bot_flow" {
  count           = local.voice_enabled ? 1 : 0
  filename        = "${local.build}/front-door-voice-bot-flow.yaml"
  file_permission = "0644"
  content = templatefile("${path.module}/../flows/voice-bot-flow.yaml.tftpl", {
    flow_name         = local.voice_bot_flow_name
    description       = "CareConnect ${var.deployment_name} voice front door: what the caller needs (speech), red-flag check. Synthetic data; demo only."
    tts_voice         = var.frontdoor_voice_tts_voice
    intents           = var.intents
    fallback_intent   = var.fallback_intent
    prompts           = var.prompts
    queues            = local.queue_names
    red_flags         = local.red_flag != null ? local.red_flag.phrases : []
    red_flag_intent   = "red_flag_symptom"
    red_flag_patterns = var.voice.red_flag_patterns
    # The first red-flag phrase in what the caller said, or "": nested If()s, one per phrase.
    symptom_expression = local.red_flag == null ? "\"\"" : join("", concat(
      [for p in local.red_flag.phrases : "If(FindString(Lower(Session.LastCollectionUtterance), ${jsonencode(p)}) >= 0, ${jsonencode(p)}, "],
      ["\"\""], [for p in local.red_flag.phrases : ")"],
    ))
  })
}

resource "genesyscloud_flow" "voice_bot" {
  count               = local.voice_enabled ? 1 : 0
  filepath            = local_file.voice_bot_flow[0].id != "" ? local_file.voice_bot_flow[0].filename : ""
  name                = local.voice_bot_flow_name
  type                = "BOT"
  update_trigger_hash = sha256("${local_file.voice_bot_flow[0].content}${local.ehr_action_ids}")
  depends_on          = [terraform_data.checks]
}

resource "local_file" "voice_flow" {
  count           = local.voice_enabled ? 1 : 0
  filename        = "${local.build}/front-door-voice-flow.yaml"
  file_permission = "0644"
  content = templatefile("${path.module}/../flows/voice-inbound-flow.yaml.tftpl", {
    flow_name          = local.voice_flow_name
    description        = "CareConnect ${var.deployment_name} voice front door: voice bot, keypad verification, attach careconnect.* participant data, transfer. Synthetic data; demo only."
    tts_voice          = var.frontdoor_voice_tts_voice
    greeting           = var.prompts["voice_greeting"]
    handoff            = var.prompts["handoff"]
    failure            = var.prompts["voice_transfer_failed"]
    prompts            = var.prompts
    bot_flow_name      = local.voice_bot_flow_name
    fallback_intent_id = var.fallback_intent.id
    unverified_queue   = local.queue_names[var.unverified_route_to]
    red_flag           = merge(local.red_flag, { voice_message = var.prompts["voice_red_flag_handoff"] })
    not_understood = {
      queue       = local.queue_names[var.voice.not_understood_route_to]
      reason_code = var.voice.not_understood_reason_code
      message     = var.prompts["voice_not_understood"]
    }
    keypad                     = local.keypad
    keypad_inter_digit_seconds = var.frontdoor_voice_keypad_timeouts.inter_digit_seconds
    keypad_no_entry_seconds    = var.frontdoor_voice_keypad_timeouts.no_entry_seconds
    max_attempts               = local.verification.max_attempts
    profile                    = var.voice.verification_profile
    data_action_category       = local.ehr.category
    data_actions               = local.ehr.names
  })
}

resource "genesyscloud_flow" "voice" {
  count    = local.voice_enabled ? 1 : 0
  filepath = local_file.voice_flow[0].id != "" ? local_file.voice_flow[0].filename : ""
  name     = local.voice_flow_name
  type     = "INBOUNDCALL"
  # Archy resolves the literal queue names in the red-flag and not-understood
  # transfers to queue IDs at publish time. Hash the queue IDs too, so a queue
  # that is recreated (new ID, same name) republishes this flow in place.
  update_trigger_hash = sha256(join("\n", concat([local_file.voice_flow[0].content],
  [for k in sort(keys(genesyscloud_routing_queue.queue)) : "${k}=${genesyscloud_routing_queue.queue[k].id}"])))
  # The voice bot must be published, and the queues must exist, before this validates.
  depends_on = [genesyscloud_flow.voice_bot, genesyscloud_routing_queue.queue, terraform_data.checks]
}

resource "genesyscloud_architect_ivr" "voice" {
  count              = local.voice_enabled ? 1 : 0
  name               = "CareConnect voice (${var.deployment_name})"
  description        = "CareConnect ${var.deployment_name} demo number. Demo only."
  dnis               = [var.frontdoor_voice_number]
  open_hours_flow_id = genesyscloud_flow.voice[0].id
  depends_on         = [terraform_data.borrowed_number]
}
