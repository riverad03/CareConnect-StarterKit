output "web_deployment_id" {
  description = "Web messaging deployment ID (the sandbox tests open guest sessions against it)."
  value       = genesyscloud_webdeployments_deployment.frontdoor.id
}

output "messenger_environment" {
  value = local.genesys.environment
}

output "genesys_domain" {
  value = local.genesys.domain
}

output "test_page" {
  description = "Serve this folder with `python3 -m http.server 8000` and open http://localhost:8000/test-page.html"
  value       = abspath(local_file.test_page.filename)
}

output "bot_flow_name" {
  value = local.bot_flow_name
}

output "self_service_intents" {
  description = "Intent IDs the bot flow hands to module 03's assistant after verification (empty without module 03). The step 1 sandbox test reads it."
  value       = local.self_service == null ? [] : local.self_service.intents
}
output "inbound_flow_name" {
  value = local.inbound_flow_name
}

output "queues" {
  description = "Queue ID (scenario) -> Genesys Cloud queue name and ID."
  value       = { for k, q in genesyscloud_routing_queue.queue : k => { name = q.name, id = q.id } }
}

output "voice_number" {
  description = "The CareConnect demo number (voice entry), or null."
  value       = local.voice_enabled ? var.frontdoor_voice_number : null
}

output "wrapup_code_ids" {
  description = "Scenario wrap-up key -> Genesys Cloud wrap-up code ID (module 02 maps after-call-work events with these)."
  value       = { for k, c in genesyscloud_routing_wrapupcode.code : k => c.id }
}
