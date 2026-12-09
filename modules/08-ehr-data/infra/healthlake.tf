# ----------------------------------------------------------------- EHR record store (Slice 2)
#
# ehr_backend picks where clinical records live:
#   dynamodb       the module's table (dynamodb.tf); nothing here is created.
#   healthlake     an AWS HealthLake FHIR R4 data store, encrypted with this
#                  module's key. Billed per hour while it exists: tear it down
#                  when you're done.
#   external_fhir  a FHIR server you run or a public test server. Records get
#                  the ID prefix cc-<deployment>- and a deployment tag, so this
#                  deployment's data can be found and deleted on a shared server.

locals {
  use_healthlake = var.ehr_backend == "healthlake"
  use_external   = var.ehr_backend == "external_fhir"
  fhir_id_prefix = local.use_external ? "cc-${var.deployment_name}-" : ""

  fhir_base_url = (
    local.use_healthlake ? awscc_healthlake_fhir_datastore.ehr[0].datastore_endpoint :
    local.use_external ? var.connectors_external_fhir_base_url : null
  )

  fhir_credentials_arn  = try(data.aws_secretsmanager_secret.fhir_token[0].arn, null)
  fhir_credentials_name = var.connectors_external_fhir_credentials_secret_name
}

resource "awscc_healthlake_fhir_datastore" "ehr" {
  count                  = local.use_healthlake ? 1 : 0
  datastore_name         = "${local.prefix}-ehr"
  datastore_type_version = "R4"

  # No preload: the loader writes the scenario pack's synthetic bundles.
  sse_configuration = {
    kms_encryption_config = {
      cmk_type   = "CUSTOMER_MANAGED_KMS_KEY"
      kms_key_id = aws_kms_key.ehr.arn
    }
  }

  tags = [
    { key = "project", value = "careconnect" },
    { key = "careconnect:module", value = local.module },
    { key = "careconnect:deployment", value = var.deployment_name },
  ]
}

# A bearer token for an external server is yours to create; this module only reads it.
data "aws_secretsmanager_secret" "fhir_token" {
  count = local.use_external && local.fhir_credentials_name != null ? 1 : 0
  name  = local.fhir_credentials_name
}

resource "terraform_data" "backend_guard" {
  input = var.ehr_backend

  lifecycle {
    precondition {
      condition     = !local.use_external || (var.connectors_external_fhir_enabled && var.connectors_external_fhir_base_url != null)
      error_message = "ehr_backend = external_fhir needs connectors.external_fhir.enabled = true and connectors.external_fhir.base_url."
    }
    precondition {
      condition     = local.use_external || var.connectors_external_fhir_base_url == null
      error_message = "connectors.external_fhir.base_url is set but ehr_backend isn't external_fhir. Remove it, or set ehr.backend: external_fhir."
    }
  }
}
