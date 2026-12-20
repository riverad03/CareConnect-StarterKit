# ----------------------------------------------------------------- where an unknown result goes: a workitem for a person
#
# When an evidence investigation finds nothing, a review is created for the named reviewer AND one Genesys Cloud Task Management
# workitem is created in this workbin, routed to the scenario pack's queue (investigation.escalation.queue). Created only when
# investigation_enabled is true. The code is src/investigation/escalation.py.
#
# Module 01 creates the queues and is applied AFTER this module (order: 12, 08, 04, 03, 01). Genesys Cloud refuses a worktype with
# assignment on and no default queue (found on the first sandbox apply, December 2026), so this module reads module 01's published
# queue_ids when it is planned. Queue found: assignment on, with that queue as the default. Not found (a first deploy, before module
# 01): assignment off, and workitems wait in the workbin; apply this module again after module 01 to turn routing on. The function
# also sets the queue per workitem at run time. Nothing about a patient is in a workitem: fixed words plus three IDs.
data "aws_ssm_parameters_by_path" "front_door" {
  count = local.inv ? 1 : 0
  path  = dirname(local.queue_ids_parameter_name)
}
data "genesyscloud_auth_division_home" "home" {
  count = local.inv ? 1 : 0
}
resource "genesyscloud_task_management_workbin" "escalation" {
  count       = local.inv ? 1 : 0
  name        = "CareConnect evidence review (${var.deployment_name})"
  description = "Evidence investigations that found no answer, for a person to take over. Created by CareConnect module 04. Demo only."
  division_id = data.genesyscloud_auth_division_home.home[0].id
}
# Assignment (ACD routing) is on only when the pack's queue exists; Genesys Cloud needs a default queue for it.
resource "genesyscloud_task_management_worktype" "escalation" {
  count              = local.inv ? 1 : 0
  name               = "CareConnect evidence review (${var.deployment_name})"
  description        = "A review of an unknown evidence result, created by CareConnect module 04. Demo only."
  default_workbin_id = genesyscloud_task_management_workbin.escalation[0].id
  division_id        = data.genesyscloud_auth_division_home.home[0].id
  assignment_enabled = local.escalation_queue_id != null
  default_queue_id   = local.escalation_queue_id
}
locals {
  # Module 01's published queue IDs: a JSON map of the pack's queue key to the Genesys Cloud queue ID.
  queue_ids_parameter_name = var.escalation_queue_ids_parameter != null ? var.escalation_queue_ids_parameter : "/careconnect/${var.deployment_name}/01-front-door/queue_ids"
  published_front_door = local.inv ? zipmap(data.aws_ssm_parameters_by_path.front_door[0].names,
  nonsensitive(data.aws_ssm_parameters_by_path.front_door[0].values)) : {}
  escalation_queue_ids    = try(jsondecode(local.published_front_door[local.queue_ids_parameter_name]), {})
  escalation_queue_id     = lookup(local.escalation_queue_ids, try(var.investigation_scenario.escalation.queue, ""), null)
  queue_ids_parameter_arn = "arn:${local.partition}:ssm:${local.region}:${local.account_id}:parameter${local.queue_ids_parameter_name}"
  escalation_env = local.inv ? {
    ESCALATION_QUEUE_KEY           = try(var.investigation_scenario.escalation.queue, "")
    ESCALATION_QUEUE_IDS_PARAMETER = local.queue_ids_parameter_name
    ESCALATION_WORKBIN_ID          = genesyscloud_task_management_workbin.escalation[0].id
    ESCALATION_WORKTYPE_ID         = genesyscloud_task_management_worktype.escalation[0].id
  } : {}
}
