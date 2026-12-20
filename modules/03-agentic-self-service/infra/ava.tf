# ----------------------------------------------------------------- the AVA
#
# Genesys Cloud Agentic Virtual Agent, defined as code. The structure (which
# tools, which inputs, which types) is here, because it mirrors module 08's
# contracts. Every word the AVA reads comes from var.ava_spec (scenario pack).
#
# What the AVA can never do: act outside these tools, or change a record
# without confirm_change(patient_confirmed = true), which module 08 enforces.
#
# The flow's inputs (patient_ref, conversation_id) can't be hidden from the AVA:
# Genesys Cloud requires a required flow input to allow fallback to the user,
# and doesn't allow a hidden type there (sandbox, 12 Nov 2026). Both are
# opaque, short-lived IDs, not patient data; the instructions forbid repeating
# them, and a typed-in value gets nothing (see the inputs block below).

locals {
  # Inputs the flow supplies (source External): the patient can't provide or override them.
  external = {
    patient_ref     = { type = "PatientRef" }
    conversation_id = { type = "ConversationId" }
  }
  # Start Context only, not tool inputs: what module 01's front door already detected (IDs, never patient
  # text). Flow-supplied like the External inputs above; the patient can't type them. Empty when unknown.
  # Genesys Cloud passes the Start Context to the AVA, whose instructions say what to do with it. Genesys Cloud rules
  # (sandbox, 20 Dec 2026): a Start Context property name needs an underscore, and its type must be a separate primitive type.
  start_context = {
    intent_id    = { type = "IntentId", description = lookup(var.ava_spec.input_types, "start_intent", "The ID of the intent the front door detected, from the flow. Empty when none.") }
    procedure_id = { type = "StartProcedureId", description = lookup(var.ava_spec.input_types, "start_procedure_id", "The ID of the procedure the front door detected, from the flow. Empty when none.") }
  }

  # tool name -> target action, inputs (name -> type, source) and output type.
  # Every tool module 03 knows; the AVA gets only the ones the scenario words
  # (local.enabled_ehr_tools, see all_tool_shapes). lookup(): a tool the
  # scenario leaves out may have no data action.
  tool_shapes = {
    get_patient_context = {
      target = { id = lookup(local.ehr_action_ids, "get_patient_context", ""), name = lookup(local.ehr_action_names, "get_patient_context", "") }
      inputs = { patient_ref = { type = "PatientRef", source = "External" } }
      output = "PatientContextResult"
    }
    list_active_medications = {
      target = { id = lookup(local.ehr_action_ids, "list_active_medications", ""), name = lookup(local.ehr_action_names, "list_active_medications", "") }
      inputs = { patient_ref = { type = "PatientRef", source = "External" } }
      output = "MedicationsResult"
    }
    prepare_medication_request = {
      target = { id = lookup(local.ehr_action_ids, "prepare_medication_request", ""), name = lookup(local.ehr_action_names, "prepare_medication_request", "") }
      inputs = {
        patient_ref   = { type = "PatientRef", source = "External" }
        medication_id = { type = "MedicationId", source = "ToolInput" }
      }
      output = "PrepareResult"
    }
    list_available_slots = {
      target = { id = lookup(local.ehr_action_ids, "list_available_slots", ""), name = lookup(local.ehr_action_names, "list_available_slots", "") }
      inputs = {
        patient_ref = { type = "PatientRef", source = "External" }
        service_id  = { type = "ServiceId", source = "ToolInput" }
      }
      output = "SlotsResult"
    }
    list_diagnostic_reports = {
      target = { id = lookup(local.ehr_action_ids, "list_diagnostic_reports", ""), name = lookup(local.ehr_action_names, "list_diagnostic_reports", "") }
      inputs = { patient_ref = { type = "PatientRef", source = "External" } }
      output = "DiagnosticReportsResult"
    }
    prepare_communication_request = {
      target = { id = lookup(local.ehr_action_ids, "prepare_communication_request", ""), name = lookup(local.ehr_action_names, "prepare_communication_request", "") }
      inputs = {
        patient_ref = { type = "PatientRef", source = "External" }
        topic_id    = { type = "RequestTopic", source = "ToolInput" }
      }
      output = "PrepareResult"
    }
    prepare_appointment = {
      target = { id = lookup(local.ehr_action_ids, "prepare_appointment", ""), name = lookup(local.ehr_action_names, "prepare_appointment", "") }
      inputs = {
        patient_ref = { type = "PatientRef", source = "External" }
        slot_id     = { type = "SlotId", source = "ToolInput" }
      }
      output = "PrepareResult"
    }
    confirm_change = {
      target = { id = lookup(local.ehr_action_ids, "confirm_change", ""), name = lookup(local.ehr_action_names, "confirm_change", "") }
      inputs = {
        patient_ref       = { type = "PatientRef", source = "External" }
        confirmation_id   = { type = "ConfirmationId", source = "ToolInput" }
        patient_confirmed = { type = "PatientConfirmed", source = "ToolInput" }
      }
      output = "ConfirmResult"
    }
    request_handoff = {
      target = { id = genesyscloud_integration_action.handoff.id, name = genesyscloud_integration_action.handoff.name }
      inputs = {
        conversation_id = { type = "ConversationId", source = "External" }
        patient_ref     = { type = "PatientRef", source = "External" }
        category        = { type = "HandoffCategory", source = "ToolInput" }
        summary         = { type = "HandoffSummary", source = "ToolInput" }
      }
      output = "HandoffResult"
    }
  }

  # With module 04 deployed: its delegated check (an A2A agent behind a data
  # action) and module 08's prepare_case, so a person can follow up.
  # merge() over a list that's empty when delegation is off: a conditional can't
  # return objects of different shapes.
  delegation_on = local.delegated ? [true] : []

  delegated_base_shapes = merge({}, [for _ in local.delegation_on : {
    (var.delegation.check_tool.name) = {
      # Version 2 (module 04's evidence investigation) only when it is on and the scenario words it; otherwise version 1, unchanged.
      target = local.investigation ? local.check_v2_action : local.delegate_action
      inputs = {
        patient_ref     = { type = "PatientRef", source = "External" }
        conversation_id = { type = "ConversationId", source = "External" }
        procedure_id    = { type = "ProcedureId", source = "ToolInput" }
      }
      output = local.investigation ? "InvestigationCheckResult" : "DelegatedCheckResult"
    }
    prepare_case = {
      target = { id = local.ehr_action_ids["prepare_case"], name = local.ehr_action_names["prepare_case"] }
      inputs = {
        patient_ref     = { type = "PatientRef", source = "External" }
        conversation_id = { type = "ConversationId", source = "External" }
        procedure_id    = { type = "ProcedureId", source = "ToolInput" }
        determination   = { type = "Determination", source = "ToolInput" }
      }
      output = "PrepareResult"
    }
  }]...)

  # The second tool of the version 2 pair: ask again about an earlier check. The task ID is a handle only; module 04 also
  # requires the verified patient_ref to belong to that task.
  investigation_shapes = merge({}, [for _ in local.investigation_on : {
    (var.investigation_ava.result_tool.name) = {
      target = local.result_action
      inputs = {
        patient_ref     = { type = "PatientRef", source = "External" }
        conversation_id = { type = "ConversationId", source = "External" }
        task_id         = { type = "TaskId", source = "ToolInput" }
      }
      output = "InvestigationCheckResult"
    }
  }]...)
  delegated_tool_shapes = merge(local.delegated_base_shapes, local.investigation_shapes)
  all_tool_shapes = merge(
    { for k, v in local.tool_shapes : k => v if k == "request_handoff" || contains(local.enabled_ehr_tools, k) },
    local.delegated_tool_shapes,
  )

  # Every tool's wording. confirm_change also applies a case when delegation is on.
  tool_texts = merge(local.base_tool_texts, local.investigation_texts)
  investigation_texts = merge({}, [for _ in local.investigation_on : {
    (var.investigation_ava.result_tool.name) = {
      description        = var.investigation_ava.result_tool.description
      input_instructions = var.investigation_ava.result_tool.input_instructions
      output_instruction = var.investigation_ava.result_tool.output_instruction
    }
  }]...)
  base_tool_texts = merge(var.ava_spec.tools, [for _ in local.delegation_on : {
    (var.delegation.check_tool.name) = {
      description        = local.investigation ? var.investigation_ava.check_tool.description : var.delegation.check_tool.description
      input_instructions = var.delegation.check_tool.input_instructions
      output_instruction = local.investigation ? var.investigation_ava.check_tool.output_instruction : var.delegation.check_tool.output_instruction
    }
    prepare_case = var.delegation.case_tool
    confirm_change = merge(var.ava_spec.tools["confirm_change"], {
      description = trimspace("${var.ava_spec.tools["confirm_change"].description} ${var.delegation.confirm_change_note}")
    })
  }]...)

  delegated_input_types = local.delegated ? [
    { name = "ProcedureId", type = "string", direction = "Input", undisclosed = false, enum = [for p in var.delegation_procedures : p.id], description = "${var.delegation.input_types["procedure_id"]} ${join("; ", [for p in var.delegation_procedures : "${p.id}: ${p.label}"])}" },
    { name = "Determination", type = "string", direction = "Input", undisclosed = false, enum = ["not_required", "required", "more_information_needed"], description = var.delegation.input_types["determination"] },
  ] : []
  # The task_id an earlier pending_review answer returned. Added only with the version 2 tools.
  investigation_input_types = local.investigation ? [
    { name = "TaskId", type = "string", direction = "Input", undisclosed = false, enum = null, description = var.investigation_ava.result_tool.input_instructions[0] },
  ] : []

  # Mirrors module 04's check_prior_authorization output contract.
  delegated_object_types = merge({}, [for _ in local.delegation_on : {
    DelegatedCheckResult = { status = "string", reason_code = "string", determination = "string", explanation = "string", case_offer = "boolean" }
  }]...)
  # Mirrors module 04's investigation_response contract (schemas/investigation_response.schema.json).
  investigation_object_types = merge({}, [for _ in local.investigation_on : {
    InvestigationCheckResult = { version = "integer", status = "string", determination = "string", reason_code = "string", message = "string", message_id = "string", task_id = "string", case_offer = "boolean", needs_person = "boolean" }
  }]...)

  # Every input type a known tool can use. Only the types the AVA's tools use are
  # declared (PatientRef and ConversationId always); wording from the scenario.
  candidate_input_types = [
    { name = "PatientRef", type = "string", direction = "Input", undisclosed = false, enum = null, description = "The verified patient's opaque reference, from the flow." },
    { name = "ConversationId", type = "string", direction = "Input", undisclosed = false, enum = null, description = "This conversation's ID, from the flow." },
    { name = "IntentId", type = "string", direction = "Input", undisclosed = false, enum = null, description = "The ID of the intent the front door detected, from the flow." },
    { name = "StartProcedureId", type = "string", direction = "Input", undisclosed = false, enum = null, description = "The ID of the procedure the front door detected, from the flow." },
    { name = "MedicationId", type = "string", direction = "Input", undisclosed = false, enum = null, description = lookup(var.ava_spec.input_types, "medication_id", "") },
    { name = "SlotId", type = "string", direction = "Input", undisclosed = false, enum = null, description = lookup(var.ava_spec.input_types, "slot_id", "") },
    { name = "ServiceId", type = "string", direction = "Input", undisclosed = false, enum = [for s in var.appointment_services : s.id], description = "${lookup(var.ava_spec.input_types, "service_id", "")} ${join("; ", [for s in var.appointment_services : "${s.id}: ${s.label}"])}" },
    { name = "ConfirmationId", type = "string", direction = "Input", undisclosed = false, enum = null, description = lookup(var.ava_spec.input_types, "confirmation_id", "") },
    { name = "PatientConfirmed", type = "boolean", direction = "Input", undisclosed = false, enum = null, description = lookup(var.ava_spec.input_types, "patient_confirmed", "") },
    { name = "HandoffCategory", type = "string", direction = "Input", undisclosed = false, enum = var.self_service.handoff_categories, description = lookup(var.ava_spec.input_types, "category", "") },
    { name = "HandoffSummary", type = "string", direction = "Input", undisclosed = false, enum = null, description = lookup(var.ava_spec.input_types, "summary", "") },
    { name = "RequestTopic", type = "string", direction = "Input", undisclosed = false, enum = [for t in var.request_topics : t.id], description = "${lookup(var.ava_spec.input_types, "topic_id", "")} ${join("; ", [for t in var.request_topics : "${t.id}: ${t.label}"])}" },
  ]
  used_input_types = toset(flatten([for k, v in local.all_tool_shapes : [for i in values(v.inputs) : i.type]]))
  input_types = [
    for t in local.candidate_input_types : t
    if contains(["PatientRef", "ConversationId", "IntentId", "StartProcedureId"], t.name) || contains(local.used_input_types, t.name)
  ]

  # Output types mirror module 08's (and the handoff's) output contracts. Only the
  # types the AVA's tools return (and the item types inside them) are declared.
  candidate_object_types = {
    Medication              = { medication_id = "string", display = "string", authored_on = "string" }
    Slot                    = { slot_id = "string", start_local = "string", display = "string" }
    DiagnosticReport        = { report_id = "string", display = "string", ready = "boolean", date = "string", reviewed = "boolean" }
    PatientContextResult    = { status = "string", reason_code = "string", first_name = "string", active_medication_count = "integer", upcoming_appointment_count = "integer" }
    MedicationsResult       = { status = "string", reason_code = "string", medications = "array:Medication" }
    SlotsResult             = { status = "string", reason_code = "string", service_label = "string", slots = "array:Slot" }
    DiagnosticReportsResult = { status = "string", reason_code = "string", reports = "array:DiagnosticReport" }
    PrepareResult           = { status = "string", reason_code = "string", summary = "string", confirmation_id = "string", expires_at = "string" }
    ConfirmResult           = { status = "string", reason_code = "string", record_id = "string" }
    HandoffResult           = { status = "string", route = "string" }
  }
  used_output_types = toset([for k, v in local.all_tool_shapes : v.output])
  used_item_types = toset(flatten([
    for name, props in local.candidate_object_types : [
      for p in values(props) : trimprefix(p, "array:") if startswith(p, "array:")
    ] if contains(local.used_output_types, name)
  ]))
  object_types = {
    for name, props in local.candidate_object_types : name => props
    if contains(local.used_output_types, name) || contains(local.used_item_types, name)
  }

  role = local.delegated ? "${var.ava_spec.role} ${var.delegation.role}" : var.ava_spec.role

  instructions = concat(var.ava_spec.instructions, local.delegated ? (local.investigation ? var.investigation_ava.instructions : var.delegation.instructions) : [], [
    "${var.ava_spec.red_flag_instruction} ${join(", ", var.red_flags)}.",
    # Genesys Cloud mechanism, not story: the calling flow transfers only after the AVA exits.
    "Whenever request_handoff succeeds, your next action is escalate_to_human_agent. Don't send a message first and don't ask anything else.",
  ])
  # Red flags are an instruction, not a guardrail: a Genesys Cloud guardrail that fires
  # replies with the guardrail message and keeps the patient in self-service, so it
  # can't hand off. A red-flag guardrail did exactly that to red-flag patients
  # (analytics reportingturns: GuardrailsViolation, no tool call; sandbox, 18 Nov 2026).
}

resource "genesyscloud_agentic_virtual_agent" "patient" {
  name       = "${var.ava_spec.name} (${var.deployment_name})"
  depends_on = [terraform_data.checks]
}

# Genesys Cloud won't edit a ProductionReady version (sandbox, 12 Nov 2026), so any
# change to the definition creates a new version, which is then published.
resource "terraform_data" "ava_definition" {
  input = sha256(jsonencode({
    spec      = var.ava_spec, red_flags = var.red_flags, self_service = var.self_service,
    services  = var.appointment_services, tools = local.all_tool_shapes, texts = local.tool_texts,
    types     = [local.input_types, local.object_types, local.delegated_input_types, local.delegated_object_types, local.investigation_input_types, local.investigation_object_types],
    role      = local.role, instructions = local.instructions,
    structure = filesha256("${path.module}/ava.tf"), # wording or wiring changes in this file also need a new version
  }))
}

resource "genesyscloud_agentic_virtual_agent_version" "patient" {
  agent_id = genesyscloud_agentic_virtual_agent.patient.id

  lifecycle {
    create_before_destroy = true
    replace_triggered_by  = [terraform_data.ava_definition]
  }

  definition {
    role         = local.role
    instructions = local.instructions
    # model: unset, the GA default (decision 7).

    events {
      type    = "UserExit"
      message = var.ava_spec.events.user_exit
    }
    events {
      type    = "Escalation"
      message = var.ava_spec.events.escalation
    }
    events {
      type                                = "Guardrails"
      message                             = var.ava_spec.events.guardrails
      violation_threshold                 = 3
      violation_threshold_crossed_message = var.ava_spec.events.guardrails_threshold_crossed
    }

    guardrails {
      dynamic "custom" {
        for_each = var.ava_spec.guardrails
        content {
          instruction = custom.value
          enabled     = true
        }
      }
    }

    settings {
      comfort_statement {
        enabled = true
      }
    }

    dynamic "tools" {
      for_each = local.all_tool_shapes
      content {
        type               = "DataAction"
        name               = tools.key
        description        = local.tool_texts[tools.key].description
        input_instructions = local.tool_texts[tools.key].input_instructions
        output             = tools.value.output

        target {
          id   = tools.value.target.id
          name = tools.value.target.name
        }

        dynamic "inputs" {
          for_each = tools.value.inputs
          content {
            target_name = inputs.key
            type        = inputs.value.type
            source      = inputs.value.source
            # Genesys Cloud rules (sandbox, 12 Nov 2026): a field the data action
            # requires must be required here, and a required External input must
            # allow fallback to the user. The flow always supplies patient_ref and
            # conversation_id, and the instructions forbid asking for identifiers.
            # If a patient ever typed one, module 08 accepts only a live verification
            # session reference (32 random characters, short TTL) and the handoff
            # function only a conversation ID format; a guess gets nothing.
            required         = true
            fallback_to_user = inputs.value.source == "External"
          }
        }

        output_instructions {
          type = "Python"
          when = "True"
          # After a handoff the AVA must exit, or the calling flow never transfers:
          # it exits when it calls Genesys Cloud's built-in escalate_to_human_agent
          # (found in the Meridian project, confirmed in this sandbox, 13 Nov 2026).
          then = tools.key == "request_handoff" ? "${local.tool_texts[tools.key].output_instruction} Call escalate_to_human_agent now, as your only action." : local.tool_texts[tools.key].output_instruction
        }

        errors {
          type = "ServiceError"
        }
      }
    }

    dynamic "types" {
      for_each = concat(local.input_types, local.delegated_input_types, local.investigation_input_types)
      content {
        name        = types.value.name
        type        = types.value.type
        direction   = types.value.direction
        description = types.value.description
        undisclosed = types.value.undisclosed
        enum_values = types.value.enum
      }
    }

    dynamic "types" {
      for_each = merge(local.object_types, local.delegated_object_types, local.investigation_object_types)
      content {
        name      = types.key
        type      = "object"
        direction = "Output"
        dynamic "properties" {
          for_each = types.value
          content {
            name     = properties.key
            type     = startswith(properties.value, "array:") ? "array" : properties.value
            items    = startswith(properties.value, "array:") ? trimprefix(properties.value, "array:") : null
            required = false
          }
        }
      }
    }

    # The Start Context: what the bot flow passes in (Flow.patient_ref, Flow.conversation_id,
    # Flow.intent, Flow.procedure_id).
    types {
      name      = "InputData"
      type      = "object"
      direction = "AgentInput"
      dynamic "properties" {
        for_each = local.external
        content {
          name     = properties.key
          type     = properties.value.type
          required = false
        }
      }
      dynamic "properties" {
        for_each = local.start_context
        content {
          name        = properties.key
          type        = properties.value.type
          description = properties.value.description
          required    = false
        }
      }
    }

    types {
      name                = "ServiceError"
      type                = "DataActionHttpError"
      status_codes        = [500, 502, 503, 504]
      default_instruction = var.ava_spec.service_error
    }
  }
}

# Flows can only call a ProductionReady AVA.
resource "genesyscloud_agentic_virtual_agent_version_publish" "patient" {
  agent_id = genesyscloud_agentic_virtual_agent.patient.id
  version  = genesyscloud_agentic_virtual_agent_version.patient.version
  status   = "ProductionReady"

  lifecycle {
    replace_triggered_by = [genesyscloud_agentic_virtual_agent_version.patient]
  }
}
