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
  description = "AWS Region for this module's resources."
  type        = string
}

variable "aws_account_id" {
  description = "Optional guard: the plan fails if your AWS credentials point at a different account."
  type        = string
  default     = null
}

# ----------------------------------------------------------------- Genesys Cloud

variable "genesys_org_id" {
  description = "Genesys Cloud organization ID. Used as the external ID on the role Genesys Cloud assumes."
  type        = string
  validation {
    condition     = can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.genesys_org_id))
    error_message = "Set genesys_org_id to your Genesys Cloud organization ID (a UUID)."
  }
}

variable "genesys_aws_account_id" {
  description = <<-EOT
    Genesys Cloud's production AWS account, trusted to assume the invoke role.
    The default is the account Genesys documents for core and satellite regions.
    The European Sovereign Region (Brandenburg) and FedRAMP (US-East-2) use
    different accounts: see Genesys Cloud Resource Center, "Create IAM resources
    to invoke an AWS Lambda function" (https://help.genesys.cloud/?p=178689).
  EOT
  type        = string
  default     = "765628985471" # careconnect:allow-hardcoded Genesys-owned vendor account documented by Genesys, not ours
}

# ----------------------------------------------------------------- scenario (from the scenario pack)

variable "verification" {
  description = "Verification factors (scenario pack: steps/1-front-door.yaml#verification)."
  type = object({
    primary_factors        = list(string)
    disambiguation_factors = optional(list(string), [])
    max_attempts           = optional(number, 2)
  })
}

variable "verification_profiles" {
  description = "Other ways to verify, by name, each with its own lookup (scenario pack: steps/1-front-door.yaml#verification_profiles). verify_patient takes the name as `profile`. Empty = only the default verification."
  type = map(object({
    primary_factors        = list(string)
    disambiguation_factors = optional(list(string), [])
  }))
  default = {}
  validation {
    condition     = alltrue([for k, p in var.verification_profiles : can(regex("^[a-z][a-z0-9_]{0,31}$", k)) && length(p.primary_factors) > 0])
    error_message = "Profile names are lowercase identifiers (up to 32 characters), and each profile needs primary factors."
  }
}

variable "medication_requests" {
  description = "Eligibility rules and wording for medication requests (scenario pack: steps/2-self-service.yaml#medication_requests). null = no medication requests: list_active_medications and prepare_medication_request get no data actions."
  type = object({
    label = string
    eligibility = object({
      max_days_since_authored = number
      excluded_terms          = optional(list(string), [])
    })
    reason_codes     = optional(map(string), {})
    summary_template = string
  })
  default = null
}

variable "diagnostic_reports" {
  description = "Which DiagnosticReport categories count and which statuses mean ready or pending (scenario pack: steps/2-self-service.yaml#diagnostic_reports). Only a report's name, whether it is ready, its date and whether it was reviewed leave this module, never values. null = no list_diagnostic_reports data action."
  type = object({
    label            = optional(string, "")
    categories       = list(string)
    ready_statuses   = list(string)
    pending_statuses = optional(list(string), [])
  })
  default = null
}

variable "communication_requests" {
  description = "Topics a patient can ask a person to follow up on, and the wording read back before confirming (scenario pack: steps/2-self-service.yaml#communication_requests). null = no prepare_communication_request data action."
  type = object({
    label            = string
    topics           = list(object({ id = string, label = string }))
    reason_codes     = optional(map(string), {})
    summary_template = string
  })
  default = null
  validation {
    condition     = var.communication_requests == null ? true : alltrue([for t in var.communication_requests.topics : can(regex("^[a-z][a-z0-9_]{0,63}$", t.id))])
    error_message = "communication_requests topic ids must match ^[a-z][a-z0-9_]{0,63}$."
  }
}

variable "appointments" {
  description = "Bookable services and weekly hours (scenario pack: steps/2-self-service.yaml#appointments)."
  type = object({
    label                = optional(string, "")
    timezone             = string
    booking_horizon_days = number
    min_notice_hours     = number
    services = list(object({
      id               = string
      label            = string
      duration_minutes = number
      hours            = map(list(string))
    }))
    summary_template = string
  })
}

variable "plans" {
  description = "Fictional plans for prior authorization (scenario pack: steps/3-multi-agent.yaml#plans). Empty = no coverage operations."
  type        = list(object({ id = string, label = string }))
  default     = []
}

variable "payer_map" {
  description = "Payer name in the synthetic records -> fictional plan ID (scenario pack: steps/3-multi-agent.yaml#payer_map). Payer names never leave this module."
  type        = map(string)
  default     = {}
}

variable "default_plan" {
  description = "Plan ID for a payer missing from payer_map, and for a patient with no active coverage (scenario pack: steps/3-multi-agent.yaml#default_plan)."
  type        = string
  default     = ""
  validation {
    condition     = var.default_plan == "" || contains([for p in var.plans : p.id], var.default_plan)
    error_message = "default_plan must be one of the plans' IDs."
  }
}

variable "facts" {
  description = "Yes/no facts computed from Condition codes (scenario pack: steps/3-multi-agent.yaml#facts). Only the yes/no leaves this module."
  type        = list(object({ id = string, condition_codes = list(string) }))
  default     = []
}

variable "procedures" {
  description = "Procedures a benefits case can be about; only id and label are used here (scenario pack: steps/3-multi-agent.yaml#procedures)."
  type        = list(object({ id = string, label = string }))
  default     = []
}

variable "case" {
  description = "Benefits case settings (scenario pack: steps/3-multi-agent.yaml#case)."
  type = object({
    offer_for = list(string)
    label     = string
    summary   = string
  })
  default = null
}

variable "connectors_servicenow_enabled" {
  description = "Open benefits cases in ServiceNow through connectors/servicenow (deploy the connector first). The EHR keeps a Task that points at the case."
  type        = bool
  default     = false
}

variable "confirmation" {
  description = "Two-step change settings (scenario pack: steps/2-self-service.yaml#confirmation)."
  type        = object({ ttl_minutes = number })
  default     = { ttl_minutes = 10 }
}

# ----------------------------------------------------------------- module options

variable "session_ttl_minutes" {
  description = "How long a patient_ref from verify_patient stays valid."
  type        = number
  default     = 60
}

variable "genesys_transport" {
  description = <<-EOT
    How Genesys Cloud reaches the EHR functions.
      web_services (default): Web Services Data Actions call an Amazon API Gateway HTTPS
        endpoint with a shared API key. No cross-account IAM trust is needed, so this works in
        accounts whose security controls deny roles trusted by outside accounts.
      lambda: AWS Lambda Data Actions assume an IAM role trusted by Genesys Cloud's AWS account
        (the pattern in Genesys's Lambda data actions documentation).
  EOT
  type        = string
  default     = "web_services"
  validation {
    condition     = contains(["web_services", "lambda"], var.genesys_transport)
    error_message = "genesys_transport must be web_services or lambda."
  }
}

variable "api_throttle" {
  description = "API Gateway throttling for the web_services transport (requests per second, burst)."
  type        = object({ rate = number, burst = number })
  default     = { rate = 20, burst = 40 }
}

variable "secure_read_actions" {
  description = <<-EOT
    Mark the read data actions as secure. Genesys Cloud only lets voice bot, secure call and
    common module flows call secure data actions; web messaging flows (inbound message and
    digital bot flows) can't. Module 01's web messaging front door therefore needs this false.
    Non-secure actions' inputs and outputs can appear in Genesys flow execution data, which is
    acceptable here only because CareConnect uses synthetic data. Write actions follow
    ehr_secure_write_actions (secure by default).
  EOT
  type        = bool
  default     = false
}

variable "ehr_write_operations" {
  description = "Parameters-file switch for the write data actions (ehr.write_operations). Either this or enable_write_operations turns them on."
  type        = bool
  default     = false
}

variable "ehr_secure_write_actions" {
  description = "Mark the write data actions as secure (ehr.secure_write_actions). Digital bot flows, where module 03's AVA runs, can't call secure data actions."
  type        = bool
  default     = true
}

variable "enable_write_operations" {
  description = "Create the write data actions and let Genesys Cloud invoke the write function. Off until module 03 (Slice 4)."
  type        = bool
  default     = false
}

# ----------------------------------------------------------------- EHR backend (Slice 2)

variable "ehr_backend" {
  description = <<-EOT
    Where the synthetic clinical records live. Verification lookups, sessions and
    confirmations stay in this module's DynamoDB table on every backend.
      dynamodb (default): the same table. Lowest cost, nothing to wait for.
      healthlake: an AWS HealthLake FHIR R4 data store created by this module. It bills
        per hour while it exists (about $0.27/hour) and takes a few minutes to create.
      external_fhir: a FHIR R4 server you point at (connectors.external_fhir.base_url).
  EOT
  type        = string
  default     = "dynamodb"
  validation {
    condition     = contains(["dynamodb", "healthlake", "external_fhir"], var.ehr_backend)
    error_message = "ehr_backend must be dynamodb, healthlake or external_fhir."
  }
}

variable "connectors_external_fhir_enabled" {
  description = "Turn on the external FHIR connector. Needed for ehr_backend = external_fhir."
  type        = bool
  default     = false
}

variable "connectors_external_fhir_base_url" {
  description = "FHIR R4 base URL of the external server (https). Public test servers are shared: synthetic data only."
  type        = string
  default     = null
  validation {
    condition     = var.connectors_external_fhir_base_url == null || can(regex("^https://", var.connectors_external_fhir_base_url))
    error_message = "connectors_external_fhir_base_url must start with https://."
  }
}

variable "connectors_external_fhir_credentials_secret_name" {
  description = "Optional Secrets Manager secret name holding a bearer token for the external server. Public test servers need none."
  type        = string
  default     = null
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention for the Lambda functions (demo default)."
  type        = number
  default     = 7
}
