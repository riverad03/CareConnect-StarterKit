# ----------------------------------------------------------------- Genesys Cloud -> AWS
#
# This is where Genesys Cloud and AWS meet. The Amazon EventBridge integration
# makes Genesys Cloud publish events for the listed topics to your AWS account
# and Region. It creates a *partner event source* there, named
#   aws.partner/genesys.com/cloud/<org id>/<eventSourceSuffix>
# and nothing is delivered until an event bus is associated with it
# (eventbridge.tf). No polling, no notification channels to keep alive.

resource "genesyscloud_integration" "eventbridge" {
  intended_state   = "ENABLED"
  integration_type = "amazon-eventbridge-source"

  config {
    name = "CareConnect events (${var.deployment_name})"
    properties = jsonencode({
      awsAccountId      = local.account_id
      awsAccountRegion  = local.region
      eventSourceSuffix = local.event_source_suffix
      # Only the topics step 7 needs. Each topic is a firehose for the whole org,
      # so subscribe narrowly and filter again in the EventBridge rule.
      eventFilter = var.topic_filters
    })
    advanced = jsonencode({})
    notes    = "CareConnect ${var.deployment_name} module 02. Demo only."
  }
}

# ----------------------------------------------------------------- where the care-plan tasks go
#
# Each task becomes a Genesys Cloud workitem in this workbin. Workitems aren't
# routed in this demo (assignment_enabled = false): they wait in the workbin.
# To route them, set default_queue_id and assignment_enabled = true on the worktype.

data "genesyscloud_auth_division_home" "home" {}

resource "genesyscloud_task_management_workbin" "followup" {
  name        = "CareConnect follow-up (${var.deployment_name})"
  description = "Care-plan tasks created after CareConnect conversations wrap up. Demo only."
  division_id = data.genesyscloud_auth_division_home.home.id
}

resource "genesyscloud_task_management_worktype" "care_plan" {
  name               = "CareConnect care-plan task (${var.deployment_name})"
  description        = "A follow-up task created by CareConnect module 02 from a wrap-up code. Demo only."
  default_workbin_id = genesyscloud_task_management_workbin.followup.id
  division_id        = data.genesyscloud_auth_division_home.home.id
  assignment_enabled = false
}
