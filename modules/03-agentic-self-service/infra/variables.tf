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
  description = "AWS Region for this module's resources (the same as module 08)."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

variable "genesys_org_id" {
  description = "Genesys Cloud organization ID (recorded in outputs for the eval harness)."
  type        = string
  default     = null
}

variable "genesys_region" {
  description = "Genesys Cloud region (for example us-west-2)."
  type        = string
}

variable "adapters_ava_mcp" {
  description = "How the AVA reaches its tools: lambda_data_actions (GA path, built) or agentcore_gateway_mcp (built when AVA's MCP connectivity ships)."
  type        = string
  default     = "lambda_data_actions"
  validation {
    condition     = var.adapters_ava_mcp == "lambda_data_actions"
    error_message = "Only the GA path (lambda_data_actions) is built in v1. agentcore_gateway_mcp arrives when AVA's expanded MCP connectivity is GA."
  }
}

# ----------------------------------------------------------------- other modules (deployed outputs)
variable "genesys_secret_arn" {
  description = "Secrets Manager secret with the Genesys OAuth client ({client_id, client_secret}). Null = module 12's output."
  type        = string
  default     = null
}
variable "genesys_secret_kms_key_arn" {
  description = "KMS key that encrypts genesys_secret_arn. Null = module 12's output."
  type        = string
  default     = null
}
variable "ehr_data_actions" {
  description = <<-EOT
    Module 08's data actions: operation -> Genesys Cloud data action ID (ids) and name (names),
    and whether the write actions are deployed. Leave null to read module 08's published outputs
    (/careconnect/<deployment>/08-ehr-data/data_action_ids, data_action_names,
    write_operations_enabled). Set it to use data actions you already have.
  EOT
  type = object({
    ids                      = map(string)
    names                    = map(string)
    write_operations_enabled = bool
  })
  default = null
}
# ----------------------------------------------------------------- scenario (from the scenario pack)

variable "ava_spec" {
  description = "Every word the AVA is given: role, instructions, red-flag instruction, guardrails, events, tool texts and input type descriptions (steps/2-self-service.yaml#ava)."
  type = object({
    name                 = string
    role                 = string
    instructions         = list(string)
    red_flag_instruction = string
    guardrails           = list(string)
    events = object({
      user_exit                    = string
      escalation                   = string
      guardrails                   = string
      guardrails_threshold_crossed = string
    })
    service_error = string
    tools = map(object({
      description        = string
      input_instructions = list(string)
      output_instruction = string
    }))
    input_types = map(string)
  })
}

variable "self_service" {
  description = "Which intents go to the AVA, its handoff categories and routes (module 01 queue keys) (steps/2-self-service.yaml#self_service)."
  type = object({
    intents            = list(string)
    handoff_categories = list(string)
    handoff_routes     = map(string)
  })
  validation {
    condition     = contains(var.self_service.handoff_categories, "red_flag") && contains(keys(var.self_service.handoff_routes), "red_flag") && contains(keys(var.self_service.handoff_routes), "default")
    error_message = "self_service needs a red_flag category, and handoff_routes for red_flag and default."
  }
}

variable "delegation" {
  description = <<-EOT
    What the AVA adds when module 04 (multi-agent) is deployed with the same deployment name
    (steps/3-multi-agent.yaml#ava): the intents it then handles, role and instruction wording,
    the delegated check tool's name and texts, the case tool's texts, and input type descriptions.
    null, or module 04 not deployed: the AVA is unchanged.
  EOT
  type = object({
    intents      = list(string)
    role         = string
    instructions = list(string)
    check_tool = object({
      name               = string
      description        = string
      input_instructions = list(string)
      output_instruction = string
    })
    case_tool = object({
      description        = string
      input_instructions = list(string)
      output_instruction = string
    })
    confirm_change_note = optional(string, "")
    input_types         = map(string)
  })
  default = null
}

variable "investigation_ava" {
  description = <<-EOT
    What the AVA says and does when module 04's evidence investigation is on
    (steps/3-multi-agent.yaml#investigation.ava). Used only when module 04 publishes real version 2 data actions
    (its check_v2_action_id and result_action_id are not "-"). Then the AVA's check tool uses the version 2 action, a
    second tool asks again about an earlier check, and these instructions replace the delegation's.
    null, or module 04's investigation off: the AVA keeps the version 1 check exactly as before.
  EOT
  type = object({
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
  })
  default = null
}
variable "delegation_procedures" {
  description = "Procedures the delegated check knows (steps/3-multi-agent.yaml#procedures). Their IDs are the only values the AVA may pass as procedure_id."
  type        = list(object({ id = string, label = string }))
  default     = []
}

variable "appointment_services" {
  description = "Bookable services (steps/2-self-service.yaml#appointments.services). Their IDs are the only values the AVA may pass as service_id."
  type        = list(object({ id = string, label = string }))
}

variable "request_topics" {
  description = "Topics a patient can ask a person to follow up on (steps/2-self-service.yaml#communication_requests.topics). Their IDs are the only values the AVA may pass as topic_id. Needed only when the scenario words prepare_communication_request."
  type        = list(object({ id = string, label = string }))
  default     = []
}

variable "red_flags" {
  description = "Red-flag phrases (rules/red-flags.yaml). Added to the AVA's instructions (not its guardrails, which can't hand off): any of them means an immediate handoff."
  type        = list(string)
}

# ----------------------------------------------------------------- module options

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the function and the API (demo default)."
  type        = number
  default     = 7
}
