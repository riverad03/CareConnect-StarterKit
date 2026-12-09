# ----------------------------------------------------------------- stand-in (no module 01)
#
# Module 01 normally owns the queue whose conversations get triaged. When it
# isn't deployed and nurse_queue_id isn't set, this module creates its own
# empty queue, so the trigger has a queue to watch and the module deploys on
# its own. src/triage/try_it.py tier 1 doesn't need a queue at all.
# With module 01 present (or the variable set) nothing here is created.
# terraform destroy removes it with the module.

resource "genesyscloud_routing_queue" "standin" {
  count = local.use_standin ? 1 : 0

  name        = "CareConnect Triage (${var.deployment_name})"
  description = "CareConnect ${var.deployment_name} module 05 stand-in queue for trying the module without module 01. Demo only."
}
