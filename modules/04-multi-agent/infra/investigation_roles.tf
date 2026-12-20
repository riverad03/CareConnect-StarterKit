# The reviewer role (Genesys Cloud), created only while the investigation is on and investigation.manage_reviewer_role is true.
# The review API checks membership of this role by NAME on every call (src/investigation/roles.py); the permissions below are what a
# reviewer's own Genesys Cloud session needs to do the job. No admin permissions. Sources (each string is in the org's permission
# catalog, GET /api/v2/authorization/permissions, and in the endpoint's x-inin-requires-permissions in the Platform API swagger):
#   conversation:communication:view      GET  /api/v2/conversations/{id}  (the panel's "is this person on the chat" check uses the caller's own token)
#   conversation:message:create          POST /api/v2/conversations/messages/{id}/communications/{id}/messages  (send the fixed wording into the chat)
#   conversation:webmessaging:create     the same endpoint; Genesys documents either one as enough (ANY), a web messaging chat may need this one
#   workitems:workitem:view|edit|accept|assign   GET and PATCH /api/v2/taskmanagement/workitems/{id}, PATCH .../assignment (see and work the review's workitem)
#   workitems:worktype:view              GET /api/v2/taskmanagement/worktypes/{id}  (the workitem's statuses)
locals {
  manage_reviewer_role = local.inv && var.investigation_manage_reviewer_role
  reviewer_permissions = {
    "conversation:communication" = ["view"]
    "conversation:message"       = ["create"]
    "conversation:webmessaging"  = ["create"]
    "workitems:workitem"         = ["view", "edit", "accept", "assign"]
    "workitems:worktype"         = ["view"]
  }
}
resource "genesyscloud_auth_role" "reviewer" {
  count       = local.manage_reviewer_role ? 1 : 0
  name        = var.investigation_scenario.review.role_name
  description = "CareConnect ${var.deployment_name} module 04: may read and decide evidence reviews and work their workitems. Demo only. Permissions are managed by Terraform."
  dynamic "permission_policies" {
    for_each = local.reviewer_permissions
    content {
      domain      = split(":", permission_policies.key)[0]
      entity_name = split(":", permission_policies.key)[1]
      action_set  = permission_policies.value
    }
  }
  depends_on = [terraform_data.checks]
}
# An org that already has a role with this name (made by hand): the apply imports it. Terraform then owns its permission list.
import {
  for_each = local.manage_reviewer_role && var.investigation_reviewer_role_import_id != null ? toset([var.investigation_reviewer_role_import_id]) : toset([])
  to       = genesyscloud_auth_role.reviewer[0]
  id       = each.value
}
