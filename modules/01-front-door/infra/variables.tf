# ----------------------------------------------------------------- deployment

variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.deployment_name))
    error_message = "Use 2-20 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "aws_region" {
  description = "AWS Region (module 01 only reads module 08's outputs from SSM and publishes its own)."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

variable "genesys_region" {
  description = "Genesys Cloud region (for example us-west-2). Sets the Messenger environment for the test page."
  type        = string
}

variable "adapters_navigator" {
  description = "Navigator adapter flag. Only the GA path, architect_inbound_flow, is built in v1."
  type        = string
  default     = "architect_inbound_flow"
  validation {
    condition     = var.adapters_navigator == "architect_inbound_flow"
    error_message = "Only architect_inbound_flow is available in v1. The Navigator path is built when Navigator is GA."
  }
}

variable "frontdoor_agent_email" {
  description = "Genesys Cloud user to add to the CareConnect queues, so you can answer demo conversations. null adds nobody."
  type        = string
  default     = null
}

variable "frontdoor_enable_transcription" {
  description = "Turn on Genesys voice transcription for the CareConnect queues (step 5, module 06). Needs the org setting to allow queue-level transcription and call recording on the trunk."
  type        = bool
  default     = false
}

# Minimal voice entry (Slice 3). Null number = no voice entry.

variable "frontdoor_voice_number" {
  description = "An org phone number (E.164) for the CareConnect call route. Null = no voice entry."
  type        = string
  default     = null
  validation {
    condition     = var.frontdoor_voice_number == null || can(regex("^\\+[1-9][0-9]{7,14}$", var.frontdoor_voice_number))
    error_message = "frontdoor_voice_number must be E.164, for example +15555550100."
  }
}

variable "frontdoor_voice_route_to" {
  description = "Scenario queue ID voice calls go to."
  type        = string
  default     = "nurse_line"
}

variable "frontdoor_voice_tts_voice" {
  description = "Genesys Enhanced TTS voice for the voice front door. Bot flows on voice need Genesys Enhanced TTS."
  type        = string
  default     = "en-US-JennyNeural"
}

variable "frontdoor_voice_keypad_timeouts" {
  description = "Keypad timing for voice verification: seconds allowed between digits, and before the first digit."
  type = object({
    inter_digit_seconds = optional(number, 5)
    no_entry_seconds    = optional(number, 10)
  })
  default = {}
}

variable "frontdoor_voice_borrow_from_route" {
  description = "Demo only: name of another call route that holds the number. It's taken on apply and given back on destroy."
  type        = string
  default     = null
}

variable "messenger_allowed_domains" {
  description = <<-EOT
    Domains allowed to load the Messenger (for example ["demo.example.com"]). Empty allows all
    domains, which the local test page needs because Genesys Cloud doesn't accept localhost.
    Demo-only: set real domains before putting the page anywhere public.
  EOT
  type        = list(string)
  default     = []
}

# ----------------------------------------------------------------- module 08 (EHR) data actions

variable "ehr_data_actions" {
  description = <<-EOT
    Module 08's data action category and names. Leave null to read them from module 08's
    published outputs (SSM /careconnect/<deployment>/08-ehr-data/). Set it when module 08 is
    deployed separately or you use your own data actions with the same contracts.
  EOT
  type = object({
    category = string
    names = object({
      verify_patient      = string
      get_patient_context = string
    })
  })
  default = null
}

# ----------------------------------------------------------------- scenario (from the scenario pack)

variable "verification" {
  description = "Verification factors and retry limit (scenario pack: steps/1-front-door.yaml#verification)."
  type = object({
    primary_factors        = list(string)
    disambiguation_factors = optional(list(string), [])
    max_attempts           = optional(number, 2)
  })
  validation {
    condition     = var.verification.max_attempts >= 1 && var.verification.max_attempts <= 5
    error_message = "max_attempts must be between 1 and 5."
  }
}

variable "intents" {
  description = "Intents the front door detects (scenario pack: steps/1-front-door.yaml#intents). voice_samples are extra training phrases for the voice bot."
  type = list(object({
    id            = string
    label         = string
    samples       = list(string)
    voice_samples = optional(list(string), [])
    # Training phrases that name a procedure; {procedure} stands for each procedure name. An intent with
    # templates also reads the procedure from the message (a list entity) and passes its ID on.
    procedure_templates = optional(list(string), [])
    route_to            = string
  }))
}
variable "procedures" {
  description = "Procedures the front door can recognise in a message (scenario pack: steps/3-multi-agent.yaml#procedures). The id is what is passed on, never the patient's words; label and synonyms are the names the NLU list entity matches."
  type = list(object({
    id       = string
    label    = string
    synonyms = optional(list(string), [])
  }))
  default = []
}

variable "verification_profiles" {
  description = "Module 08's other verification profiles (scenario pack: steps/1-front-door.yaml#verification_profiles). The voice front door keys in its profile's primary factors."
  type = map(object({
    primary_factors        = list(string)
    disambiguation_factors = optional(list(string), [])
  }))
  default = {}
}

variable "voice" {
  description = "Voice front door settings (scenario pack: steps/1-front-door.yaml#voice): the verification profile, where not-understood callers go (a queue key and reason code), and how callers phrase a red flag ({phrase} patterns)."
  type = object({
    verification_profile       = string
    not_understood_route_to    = string
    not_understood_reason_code = string
    red_flag_patterns          = optional(list(string), ["{phrase}"])
  })
  default = null
}

variable "fallback_intent" {
  description = "Intent used when none is detected (scenario pack: steps/1-front-door.yaml#fallback_intent)."
  type        = object({ id = string, route_to = string })
}

variable "unverified_route_to" {
  description = "Queue ID (from var.queues) for patients who couldn't be verified."
  type        = string
}

variable "red_flags" {
  description = "Phrases that send a patient straight to red_flag_routing.route_to when they appear in the first message (scenario pack: rules/red-flags.yaml#red_flags). Empty = no check."
  type        = list(string)
  default     = []
  validation {
    condition     = alltrue([for p in var.red_flags : !strcontains(p, "\"") && lower(p) == p])
    error_message = "Red-flag phrases must be lowercase and can't contain double quotes."
  }
}

variable "red_flag_routing" {
  description = "Where a red flag in the first message goes, before verification: a queue key, the intent and the reason code to attach (scenario pack: steps/1-front-door.yaml#red_flag_routing)."
  type = object({
    route_to    = string
    intent      = string
    reason_code = string
  })
  default = null
}

variable "prompts" {
  description = "Everything the front door says (scenario pack: steps/1-front-door.yaml#prompts). No double quotes."
  type        = map(string)
  validation {
    condition     = alltrue([for p in values(var.prompts) : !strcontains(p, "\"")])
    error_message = "Prompts can't contain double quotes."
  }
}

variable "queues" {
  description = "Queues the story routes to (scenario pack: organization.yaml#queues)."
  type = list(object({
    id      = string
    name    = string
    purpose = optional(string, "")
  }))
}

variable "wrap_up_codes" {
  description = <<-EOT
    Wrap-up codes agents pick at the end of a conversation (scenario pack:
    steps/7-follow-up.yaml#wrap_up_codes). Only the keys and display names are
    used here; module 02 reads the rest. Empty map = no CareConnect codes.
  EOT
  type        = map(object({ name = string }))
  default     = {}
}
