# ----------------------------------------------------------------- step 2: hand verified patients to self-service
#
# Optional. When module 03 (agentic self-service) is deployed with the same
# deployment name, the inbound message flow calls its bot flow for verified
# patients whose intent is one of module 03's self-service intents. The AVA's
# handoff tool writes careconnect.handoff_route; the flow transfers there.
# Without module 03 (or with frontdoor_self_service = false), nothing changes.

variable "frontdoor_self_service" {
  description = "Use module 03's self-service bot flow when it's deployed. false keeps every conversation on the Slice 1 routing."
  type        = bool
  default     = true
}

data "aws_ssm_parameters_by_path" "self_service" {
  path = "/careconnect/${var.deployment_name}/03-agentic-self-service"
}

locals {
  ss_params = zipmap(
    [for n in data.aws_ssm_parameters_by_path.self_service.names : reverse(split("/", n))[0]],
    nonsensitive(data.aws_ssm_parameters_by_path.self_service.values),
  )
  ss_bot_flow_name = lookup(local.ss_params, "bot_flow_name", "")
  self_service = var.frontdoor_self_service && local.ss_bot_flow_name != "" ? {
    bot_flow_name = local.ss_bot_flow_name
    intents       = jsondecode(lookup(local.ss_params, "self_service_intents", "[]"))
    # handoff route key -> queue name, for the queues this module created
    queues = { for k in distinct(values(jsondecode(lookup(local.ss_params, "handoff_routes", "{}")))) : k => local.queue_names[k] if contains(keys(local.queue_names), k) }
  } : null
}
