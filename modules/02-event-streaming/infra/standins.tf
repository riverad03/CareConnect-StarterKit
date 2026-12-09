# ----------------------------------------------------------------- stand-ins (no module 01)
#
# Module 01 normally owns the wrap-up codes. When it isn't deployed and
# wrapup_code_ids isn't set, this module creates its own: one code per
# follow-up key that creates tasks or reminders, and a small queue that uses
# them, so src/followup/try_it.py has somewhere to put a conversation.
# With module 01 present (or the variable set) none of this is created.
# terraform destroy removes them with the module.

resource "genesyscloud_routing_wrapupcode" "standin" {
  for_each = local.use_standins ? toset(local.active_keys) : toset([])

  name        = "${title(replace(each.key, "_", " "))} (${var.deployment_name})"
  description = "CareConnect ${var.deployment_name} module 02 stand-in wrap-up code (${each.key}). Demo only."
}

resource "genesyscloud_routing_queue" "standin" {
  count = local.use_standins ? 1 : 0

  name         = "CareConnect Follow-up (${var.deployment_name})"
  description  = "CareConnect ${var.deployment_name} module 02 stand-in queue for trying the module without module 01. Demo only."
  wrapup_codes = [for c in genesyscloud_routing_wrapupcode.standin : c.id]
}
