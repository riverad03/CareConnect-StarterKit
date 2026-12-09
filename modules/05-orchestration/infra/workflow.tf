# ----------------------------------------------------------------- the triage workflow (Genesys side)
#
# GA path for "adaptive orchestration" (BUSINESS_INTENT.md Section 6.2): a
# process automation trigger starts an Architect workflow when a conversation
# enters the Nurse Line queue, and the workflow calls run_triage. When Genesys
# Cloud Orchestrator is GA, the orchestrator adapter replaces these two
# resources; the AWS side stays the same.

locals {
  workflow_name = "CareConnect Triage (${var.deployment_name})"
}

resource "local_file" "workflow" {
  filename        = "${local.build}/triage-workflow.yaml"
  file_permission = "0644"
  content = templatefile("${path.module}/../flows/triage-workflow.yaml.tftpl", {
    flow_name            = local.workflow_name
    description          = "CareConnect ${var.deployment_name} step 4: triage a conversation that entered the triage queue. Synthetic data; demo only."
    data_action_category = local.data_action_category
    data_action_name     = genesyscloud_integration_action.run_triage.name
    timeout_seconds      = 30
  })
}

# The provider reads the file while planning; tying the path to local_file's id
# lets one apply render and upload (module 01's pattern).
resource "genesyscloud_flow" "workflow" {
  filepath            = local_file.workflow.id != "" ? local_file.workflow.filename : ""
  name                = local.workflow_name
  type                = "WORKFLOW"
  update_trigger_hash = sha256("${local_file.workflow.content}${genesyscloud_integration_action.run_triage.id}")
}

resource "genesyscloud_processautomation_trigger" "triage" {
  name        = "CareConnect triage (${var.deployment_name})"
  description = "Start the CareConnect triage workflow when a conversation enters the triage queue."
  topic_name  = "v2.detail.events.conversation.{id}.acd.start"
  enabled     = true
  # A late event is dropped rather than run against a conversation that has moved on.
  event_ttl_seconds = 60

  match_criteria = jsonencode([{
    jsonPath = "queueId"
    operator = "Equal"
    value    = local.nurse_queue_id
  }])

  target {
    id   = genesyscloud_flow.workflow.id
    type = "Workflow"
    workflow_target_settings {
      data_format = "TopLevelPrimitives"
    }
  }
}
