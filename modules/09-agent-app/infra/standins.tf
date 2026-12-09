# ----------------------------------------------------------------- stand-ins (no modules 01, 06, 07)
#
# In the journey, module 01 owns the queue the app appears on, and modules 06
# and 07 own the buses and tables the app is fed from. When one of them isn't
# deployed and its override variable isn't set, this module creates a small
# stand-in of its own, so 09 can be tried with the foundation alone:
#
# - a queue "CareConnect Agent App (<d>)", with the app's group as members,
#   for the conversation src/agent_app/try_it.py creates;
# - module 06's shapes: an insights bus and a transcript table (pk/sk, TTL
#   expires_at), encrypted with this module's key;
# - module 07's shapes: an assist bus and an assist table, the same way.
#
# The driver writes synthetic items to the tables and publishes the events on
# the buses, as 06 and 07 would. With the other modules deployed (or the
# variables set) none of this is created. terraform destroy removes it.

resource "genesyscloud_routing_queue" "standin" {
  count = local.standin_queue ? 1 : 0

  name        = "CareConnect Agent App (${var.deployment_name})"
  description = "CareConnect ${var.deployment_name} module 09 stand-in queue for trying the module without module 01. Demo only."
  groups      = [genesyscloud_group.app.id]
}

resource "aws_cloudwatch_event_bus" "insights_standin" {
  count = local.standin_transcripts ? 1 : 0
  name  = "${local.prefix}-insights"
}

resource "aws_cloudwatch_event_bus" "assist_standin" {
  count = local.standin_assist ? 1 : 0
  name  = "${local.prefix}-assist"
}

resource "aws_dynamodb_table" "transcripts_standin" {
  #checkov:skip=CKV_AWS_28:Demo-only stand-in. Items are synthetic and expire; point-in-time recovery adds cost for no use.
  count        = local.standin_transcripts ? 1 : 0
  name         = "${local.prefix}-transcripts"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.app.arn
  }
}

resource "aws_dynamodb_table" "assist_standin" {
  #checkov:skip=CKV_AWS_28:Demo-only stand-in. Items are synthetic and expire; point-in-time recovery adds cost for no use.
  count        = local.standin_assist ? 1 : 0
  name         = "${local.prefix}-assist"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.app.arn
  }
}
