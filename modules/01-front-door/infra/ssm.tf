# Outputs later modules read (for example 02 and 03 route to these queues).

locals {
  published = {
    web_deployment_id = genesyscloud_webdeployments_deployment.frontdoor.id
    bot_flow_id       = genesyscloud_flow.bot.id
    inbound_flow_id   = genesyscloud_flow.inbound.id
    queue_ids         = jsonencode({ for k, q in genesyscloud_routing_queue.queue : k => q.id })
    # Scenario wrap-up key -> Genesys Cloud wrap-up code ID (module 02 maps events with it).
    wrapup_code_ids = jsonencode({ for k, c in genesyscloud_routing_wrapupcode.code : k => c.id })
  }
}

resource "aws_ssm_parameter" "published" {
  #checkov:skip=CKV2_AWS_34:Genesys Cloud object IDs, not secrets.
  for_each = local.published

  name  = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type  = "String"
  tier  = "Standard"
  value = each.value
}
