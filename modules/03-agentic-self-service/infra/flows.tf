# Render the bot flow template and upload it. Genesys Cloud processes the Archy
# YAML server-side, so builders don't need Archy installed. The AVA must be
# ProductionReady first: a flow can't reference a TestReady AVA.
locals {
  bot_flow_name = "CareConnect Self-Service Bot (${var.deployment_name})"
}

resource "local_file" "bot_flow" {
  filename        = "${local.build}/self-service-bot-flow.yaml"
  file_permission = "0644"
  content = templatefile("${path.module}/../flows/self-service-bot-flow.yaml.tftpl", {
    flow_name   = local.bot_flow_name
    description = "CareConnect ${var.deployment_name} step 2: hand the verified patient to the AVA, then exit. Synthetic data; demo only."
    ava_name    = genesyscloud_agentic_virtual_agent.patient.name
  })
}

# The provider reads the file while planning; tying the path to local_file's id
# lets one apply render and upload (module 01's pattern).
resource "genesyscloud_flow" "bot" {
  filepath            = local_file.bot_flow.id != "" ? local_file.bot_flow.filename : ""
  name                = local.bot_flow_name
  type                = "DIGITALBOT"
  update_trigger_hash = sha256("${local_file.bot_flow.content}${genesyscloud_agentic_virtual_agent_version_publish.patient.id}")
  depends_on          = [genesyscloud_agentic_virtual_agent_version_publish.patient]
}
