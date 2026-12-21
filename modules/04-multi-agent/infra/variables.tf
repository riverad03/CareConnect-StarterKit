# ----------------------------------------------------------------- deployment

variable "deployment_name" {
  description = "Short lowercase deployment name, used in resource names and SSM paths. Must match modules 12 and 08."
  type        = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,19}$", var.deployment_name))
    error_message = "Use 2-20 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "aws_region" {
  description = "AWS Region for this module's resources (the same as modules 12 and 08). AgentCore Runtime must be available there."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

variable "ai_red_team_entry_points" {
  description = "Let the bridge accept the E10 harness's direct invocations (ai_entry_point.request), which it forwards to the agent's red-team path. Off by default; turn it on in a test deployment before running E10."
  type        = bool
  default     = false
}

# ----------------------------------------------------------------- evidence investigation (all off by default)
variable "investigation_enabled" {
  description = "Admit new evidence investigations (parameter investigation.enabled). Off: module 04 behaves exactly as before."
  type        = bool
  default     = true
}
variable "investigation_admit_new_requests" {
  description = "Accept new investigations while the feature is deployed. false drains: the version 2 routes stop admitting (they answer 404), open reviews can still be decided or expire. Used before turning investigation_enabled off."
  type        = bool
  default     = true
}
variable "investigation_verifier_enabled" {
  description = "Make the separate model check of each piece of evidence (investigation.verifier_enabled). Off is shown to reviewers as unavailable, never as a pass."
  type        = bool
  default     = false
}
variable "investigation_live_connectors_enabled" {
  description = "Reach documents through an AgentCore Gateway (MCP) target (investigation.live_connectors_enabled). Allowed when params/capabilities.yaml investigation.live_connectors_built is true."
  type        = bool
  default     = false
}
variable "investigation_reviewer_user_id" {
  description = "Optional. A Genesys Cloud user ID (a staff ID, not patient data) used only as the review workitem's preferred agent. It never limits who can decide: any holder of the scenario's reviewer role can. null: no preferred agent."
  type        = string
  default     = null
  validation {
    condition     = var.investigation_reviewer_user_id == null || can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.investigation_reviewer_user_id))
    error_message = "investigation_reviewer_user_id must be a Genesys Cloud user ID (a lowercase UUID), or null."
  }
}
variable "investigation_panel_member_ids" {
  description = "Optional. Genesys Cloud user IDs (staff, not patient data) who see the review panel next to a chat in the prior authorization queue (parameter investigation.panel_member_ids). investigation_reviewer_user_id, when set, is added. The group only decides who SEES the panel: the reviewer role decides who may read a review or decide it. Empty: nobody sees it until you add people to the group in Genesys Cloud."
  type        = list(string)
  default     = []
  validation {
    condition     = alltrue([for id in var.investigation_panel_member_ids : can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", id))])
    error_message = "investigation_panel_member_ids must be Genesys Cloud user IDs (lowercase UUIDs)."
  }
}
variable "investigation_monthly_budget_usd" {
  description = "Optional monthly AWS Budgets limit in USD for this module's cost (parameter investigation.monthly_budget_usd). null: no budget. Needs investigation_budget_alert_email and the investigation on."
  type        = number
  default     = null
  validation {
    condition     = var.investigation_monthly_budget_usd == null || var.investigation_monthly_budget_usd > 0
    error_message = "investigation_monthly_budget_usd must be above 0, or null."
  }
}
variable "investigation_budget_alert_email" {
  description = "Optional email that gets the budget's alerts at 80% and 100% (parameter investigation.budget_alert_email). A person or shared mailbox, never patient data."
  type        = string
  default     = null
  validation {
    condition     = var.investigation_budget_alert_email == null || can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.investigation_budget_alert_email))
    error_message = "investigation_budget_alert_email must be an email address, or null."
  }
}
variable "investigation_bridge_warmup_minutes" {
  description = "Optional. Invoke the bridge every this many minutes with a warm-up event it answers at once, so the first patient call after a quiet spell is quick (parameter investigation.bridge_warmup_minutes). null: no schedule, no cost. About $0.05 a month at 5."
  type        = number
  default     = null
  validation {
    condition     = var.investigation_bridge_warmup_minutes == null || (var.investigation_bridge_warmup_minutes >= 1 && var.investigation_bridge_warmup_minutes <= 60 && var.investigation_bridge_warmup_minutes == floor(var.investigation_bridge_warmup_minutes))
    error_message = "investigation_bridge_warmup_minutes must be a whole number of minutes from 1 to 60, or null."
  }
}
variable "genesys_org_id" {
  description = "Genesys Cloud organization ID (parameter genesys.org_id). Names the EventBridge partner event source that tells the module a patient's chat ended. Needed only when investigation.enabled is true."
  type        = string
  default     = null
  validation {
    condition     = var.genesys_org_id == null || can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.genesys_org_id))
    error_message = "genesys_org_id must be a lowercase UUID, or null."
  }
}
variable "genesys_region" {
  description = "Genesys Cloud region (for example us-east-1), used by the review API to resolve a reviewer's access token. Needed only when investigation.enabled is true."
  type        = string
  default     = null
}
variable "investigation_protected_retention_days" {
  description = "How long protected packets, review records, traces and quarantined packets stay in S3 before they expire. Documents are kept until teardown."
  type        = number
  default     = 30
  validation {
    condition     = var.investigation_protected_retention_days == floor(var.investigation_protected_retention_days) && var.investigation_protected_retention_days >= 1 && var.investigation_protected_retention_days <= 365
    error_message = "investigation_protected_retention_days must be a whole number from 1 to 365."
  }
}
variable "investigation_model_id" {
  description = "Bedrock model or inference profile for the investigator and the verifier only (parameters file: investigation.model_id). null: module 12's ai_model_id. The specialist's patient-facing explanation always uses ai_model_id."
  type        = string
  default     = null
  validation {
    condition     = var.investigation_model_id == null || can(regex("^[a-z0-9.:-]+$", var.investigation_model_id))
    error_message = "investigation_model_id must be a Bedrock model or inference profile ID, or null."
  }
}
variable "investigation_caps_tool_calls" {
  description = "Most tool executions in one investigation (investigation.caps.tool_calls)."
  type        = number
  default     = 14
  validation {
    condition     = var.investigation_caps_tool_calls == floor(var.investigation_caps_tool_calls) && var.investigation_caps_tool_calls >= 1 && var.investigation_caps_tool_calls <= 20
    error_message = "investigation_caps_tool_calls must be a whole number from 1 to 20."
  }
}
variable "investigation_caps_model_turns" {
  description = "Most model turns in one investigation (investigation.caps.model_turns)."
  type        = number
  default     = 10
  validation {
    condition     = var.investigation_caps_model_turns == floor(var.investigation_caps_model_turns) && var.investigation_caps_model_turns >= 1 && var.investigation_caps_model_turns <= 16
    error_message = "investigation_caps_model_turns must be a whole number from 1 to 16."
  }
}
variable "investigation_caps_seconds" {
  description = "Most seconds of wall clock time in one investigation, excluding human review (investigation.caps.seconds)."
  type        = number
  default     = 45
  validation {
    condition     = var.investigation_caps_seconds == floor(var.investigation_caps_seconds) && var.investigation_caps_seconds >= 5 && var.investigation_caps_seconds <= 120
    error_message = "investigation_caps_seconds must be a whole number from 5 to 120."
  }
}
variable "investigation_caps_tokens" {
  description = "Most input plus output tokens in one investigation, a cost ceiling (investigation.caps.tokens)."
  type        = number
  default     = 70000
  validation {
    condition     = var.investigation_caps_tokens == floor(var.investigation_caps_tokens) && var.investigation_caps_tokens >= 1000 && var.investigation_caps_tokens <= 200000
    error_message = "investigation_caps_tokens must be a whole number from 1000 to 200000."
  }
}
variable "adapters_ava_a2a" {
  description = "How the AVA reaches the A2A agent: data_action_bridge (GA path, built: a data action calls this module's bridge, which is the A2A client) or native_a2a (built when Genesys Cloud AVA A2A ships)."
  type        = string
  default     = "data_action_bridge"
  validation {
    condition     = var.adapters_ava_a2a == "data_action_bridge"
    error_message = "Only the GA path (data_action_bridge) is built in v1. native_a2a arrives when Genesys Cloud AVAs can call A2A agents natively."
  }
}

# ----------------------------------------------------------------- scenario (from the scenario pack)

variable "procedures" {
  description = "Procedures the agent can check; id and label are used (steps/3-multi-agent.yaml#procedures)."
  type        = list(object({ id = string, label = string }))
  validation {
    condition     = length(var.procedures) > 0 && alltrue([for p in var.procedures : can(regex("^[a-z][a-z0-9_]{0,39}$", p.id))])
    error_message = "procedures needs at least one entry; IDs are lowercase identifiers (up to 40 characters)."
  }
}

variable "rules" {
  description = "Determination per procedure and plan, with an optional fact that changes it (steps/3-multi-agent.yaml#rules). Fictional, demo only."
  type = map(map(object({
    determination = string
    reason        = string
    unless        = optional(object({ fact = string, determination = string, reason = string }))
  })))
}

variable "default_rule" {
  description = "The determination for a plan without a rule (steps/3-multi-agent.yaml#default_rule)."
  type        = object({ determination = string, reason = string })
}

variable "reasons" {
  description = "What the patient hears for each reason code (steps/3-multi-agent.yaml#reasons)."
  type        = map(string)
  validation {
    # The result's explanation is at most 600 characters (pa_result.schema.json); a longer
    # fixed text would make every check with that reason fail as "unavailable".
    condition     = alltrue([for text in values(var.reasons) : length(text) >= 1 && length(text) <= 600])
    error_message = "Each reason text in steps/3-multi-agent.yaml#reasons must be 1 to 600 characters."
  }
}

variable "agent" {
  description = "The agent's name, description, skill and explanation prompt (steps/3-multi-agent.yaml#agent)."
  type = object({
    name               = string
    description        = string
    skill              = string
    explanation_system = string
  })
}

variable "case" {
  description = "When to offer a benefits case (steps/3-multi-agent.yaml#case); only offer_for is used here."
  type = object({
    offer_for = list(string)
    label     = optional(string, "")
    summary   = optional(string, "")
  })
}

variable "investigation_scenario" {
  description = "Evidence investigation: the supported criteria, the reviewer role, the review time limit and the fixed patient wording (steps/3-multi-agent.yaml#investigation). Used only when investigation.enabled is true."
  type = object({
    criteria = list(object({
      id             = string
      procedure_id   = string
      plan_id        = string
      definition     = string
      source_types   = list(string)
      freshness_days = number
    }))
    review = object({
      role_name = string
      ttl_hours = number
    })
    messages = object({
      pending_review      = string
      needs_info          = string
      unresolved          = string
      hold_for_specialist = optional(string) # said with the handoff when a review is open; without it the pending_review wording is used
    })
    # What the review panel (web/) shows. Story words live in the pack; the panel's code holds none. Read into the panel's config.json.
    panel = optional(object({
      title                  = string
      sign_in_text           = string
      working_text           = string
      no_review_text         = string
      criterion_heading      = string
      evidence_heading       = string
      contradictions_heading = string
      gaps_heading           = string
      withheld_text          = string
      verifier_heading       = string
      no_evidence_text       = string
      ai_notice              = string
      rationale_label        = string
      actions                = map(string)
      already_decided_text   = string
      decision_failed_text   = string
      result_heading         = string
      result_labels          = map(string)
      patient_heading        = string
      anything_else          = string
      send_label             = string
      copy_label             = string
      sent_text              = string
      copied_text            = string
      send_failed_text       = string
      follow_up_heading      = string
      follow_up_note         = string
    }))
    # Where an unknown result goes (module 01's queue key, from the pack). Optional: without it the workitem waits in the workbin.
    escalation = optional(object({
      queue            = string
      handoff_category = optional(string) # written with the deterministic handoff, as the AVA's handoff tool would (analytics)
    }))
    # What module 03's AVA says once it switches to the version 2 tools. Read by module 03 later, not by this module.
    ava = optional(object({
      instructions = list(string)
      check_tool = object({
        description        = string
        output_instruction = string
      })
      result_tool = object({
        name               = string
        description        = string
        input_instructions = list(string)
        output_instruction = string
      })
    }))
  })
  validation {
    condition = alltrue([for c in var.investigation_scenario.criteria : can(regex("^[a-z][a-z0-9_]{0,39}$", c.id))
      && contains([for p in var.procedures : p.id], c.procedure_id)
      && can(regex("^[a-z][a-z0-9_]{0,31}$", c.plan_id))
      && length(c.definition) >= 1 && length(c.definition) <= 600
      && length(c.source_types) > 0
    && c.freshness_days >= 1 && c.freshness_days <= 3650])
    error_message = "Each investigation criterion needs a lowercase ID, a configured procedure_id, a plan_id, a definition of 1 to 600 characters, at least one source type, and freshness_days from 1 to 3650."
  }
  validation {
    condition     = length(var.investigation_scenario.review.role_name) >= 1 && length(var.investigation_scenario.review.role_name) <= 100 && var.investigation_scenario.review.ttl_hours >= 1 && var.investigation_scenario.review.ttl_hours <= 720
    error_message = "investigation.review needs a role_name of 1 to 100 characters and ttl_hours from 1 to 720."
  }
  validation {
    # Each message is data action output text, and must stay within the result's 600-character limit.
    condition     = alltrue([for text in values(var.investigation_scenario.messages) : text == null || (length(text) >= 1 && length(text) <= 600)])
    error_message = "Each investigation message must be 1 to 600 characters."
  }
}
# ----------------------------------------------------------------- other modules' outputs (overrides for a copied module)
variable "escalation_queue_ids_parameter" {
  description = "The SSM parameter holding module 01's queue IDs (a JSON map of queue key to queue ID), read at run time to route an unknown result's workitem. Default: module 01's published queue_ids. Without module 01 the workitem has no queue and waits in the workbin."
  type        = string
  default     = null
}

variable "ehr_read_function_name" {
  description = "Module 08's read function. Default: module 08's published read_function_name."
  type        = string
  default     = null
}

variable "ehr_write_function_name" {
  description = "Module 08's write function (the bridge records each check there, so a benefits case needs a real one). Default: module 08's published write_function_name."
  type        = string
  default     = null
}

# ----------------------------------------------------------------- module options

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the agent, the bridge and the API (demo default)."
  type        = number
  default     = 7
}
variable "investigation_manage_reviewer_role" {
  description = "Create and own the scenario's reviewer role (investigation.review.role_name) in Genesys Cloud, with exactly the permissions a reviewer needs for the review panel and the review queue (parameter investigation.manage_reviewer_role). false: you manage the role yourself in Genesys Cloud. Used only when the investigation is on."
  type        = bool
  default     = true
}
variable "investigation_reviewer_role_import_id" {
  description = "Optional. The ID of a reviewer role that already exists in the org under the scenario's role name (parameter investigation.reviewer_role_import_id). The apply then imports it instead of creating one, and Terraform owns its permission list from then on. null: create a new role. Needs investigation_manage_reviewer_role."
  type        = string
  default     = null
  validation {
    condition     = var.investigation_reviewer_role_import_id == null || can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.investigation_reviewer_role_import_id))
    error_message = "investigation_reviewer_role_import_id must be a Genesys Cloud role ID (a lowercase UUID), or null."
  }
}
