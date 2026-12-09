# ----------------------------------------------------------------- Genesys Cloud side
#
# The integration point on the Genesys side: an Interaction Widget that opens
# the app next to each call on the CareConnect queue, and an OAuth client the
# app signs agents in with (Authorization Code with PKCE: no secret in the browser).

resource "genesyscloud_oauth_client" "app" {
  name                     = "CareConnect agent app (${var.deployment_name})"
  description              = "CareConnect ${var.deployment_name} module 09: agents sign in to the assist panel (PKCE). Demo only."
  authorized_grant_type    = "CODE"
  registered_redirect_uris = [local.app_url]
  scopes                   = ["conversations:readonly", "users:readonly"]
  depends_on               = [terraform_data.checks]
}

data "genesyscloud_user" "agent" {
  count = var.frontdoor_agent_email == null ? 0 : 1
  email = var.frontdoor_agent_email
}

# Who sees the app. Genesys Cloud hides an Interaction Widget from everyone
# when no group is set, so the module creates one.
resource "genesyscloud_group" "app" {
  name          = "CareConnect agent app (${var.deployment_name})"
  description   = "CareConnect ${var.deployment_name}: agents who see the assist panel. Demo only."
  type          = "official"
  visibility    = "members"
  rules_visible = false
  member_ids    = [for u in data.genesyscloud_user.agent : u.id]
  owner_ids     = [for u in data.genesyscloud_user.agent : u.id]
}

resource "genesyscloud_integration" "widget" {
  intended_state   = "ENABLED"
  integration_type = "embedded-client-app-interaction-widget"

  config {
    name = "CareConnect assist (${var.deployment_name})"
    properties = jsonencode({
      # Genesys Cloud fills the {{...}} placeholders for each interaction.
      url               = "${local.app_url}?conversationId={{gcConversationId}}&gcHostOrigin={{gcHostOrigin}}&gcTargetEnv={{gcTargetEnv}}&gcLangTag={{gcLangTag}}"
      sandbox           = "allow-scripts,allow-same-origin,allow-forms,allow-modals,allow-popups"
      permissions       = "clipboard-write"
      groups            = [genesyscloud_group.app.id]
      queueIdFilterList = [local.widget_queue_id]
      # Voice calls on the journey's queue. On the stand-in queue (no module 01),
      # callbacks too: the driver (src/agent_app/try_it.py) puts a callback there.
      communicationTypeFilter = local.standin_queue ? "call,callback" : "call"
      enableWorkitemFilter    = false
    })
    advanced = jsonencode({})
    notes    = "CareConnect ${var.deployment_name} module 09. Demo only."
  }

  depends_on = [aws_s3_object.dist, aws_s3_object.config]
}
