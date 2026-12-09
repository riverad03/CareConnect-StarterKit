# Web messaging: a Messenger configuration and a deployment that starts the
# front door. Allowed only on localhost, for the local test page.

resource "genesyscloud_webdeployments_configuration" "frontdoor" {
  name             = "CareConnect Front Door (${var.deployment_name})"
  description      = "CareConnect demo Messenger. Synthetic data; demo only."
  languages        = ["en-us"]
  default_language = "en-us"

  messenger {
    enabled = true
  }
}

resource "genesyscloud_webdeployments_deployment" "frontdoor" {
  name        = "CareConnect Front Door (${var.deployment_name})"
  description = "CareConnect demo web messaging, for the local test page only."
  flow_id     = genesyscloud_flow.inbound.id
  # Genesys Cloud doesn't accept localhost as an allowed domain, so the local
  # test page needs allow_all_domains. Demo-only: anyone who knows the
  # deployment ID could embed this Messenger. List real domains in
  # messenger_allowed_domains when you host a page.
  allow_all_domains = length(var.messenger_allowed_domains) == 0
  allowed_domains   = length(var.messenger_allowed_domains) == 0 ? null : var.messenger_allowed_domains

  configuration {
    id      = genesyscloud_webdeployments_configuration.frontdoor.id
    version = genesyscloud_webdeployments_configuration.frontdoor.version
  }
}

# The local test page: open it with `python3 -m http.server 8000` from
# infra/.build and browse to http://localhost:8000/test-page.html
resource "local_file" "test_page" {
  filename        = "${local.build}/test-page.html"
  file_permission = "0644"
  content = templatefile("${path.module}/../web/test-page.html.tftpl", {
    environment   = local.genesys.environment
    domain        = local.genesys.domain
    deployment_id = genesyscloud_webdeployments_deployment.frontdoor.id
    title         = "CareConnect front door (${var.deployment_name})"
  })
}
