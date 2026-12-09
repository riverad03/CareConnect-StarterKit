# ----------------------------------------------------------------- query layer
#
# A Glue table over curated/ with partition projection (no crawler, no MSCK
# REPAIR), an Athena workgroup with encrypted results and a per-query scan
# limit, and the three ready-made queries from ../queries.

locals {
  # Glue column types for the curated row (schemas/curated_conversation.schema.json).
  columns = [
    { name = "conversation_id", type = "string" },
    { name = "conversation_start", type = "string" },
    { name = "conversation_end", type = "string" },
    { name = "channel", type = "string" },
    { name = "intent", type = "string" },
    { name = "verified", type = "boolean" },
    { name = "journey_step", type = "string" },
    { name = "reason_code", type = "string" },
    { name = "handoff_category", type = "string" },
    { name = "handoff_route", type = "string" },
    { name = "reached_queue", type = "boolean" },
    { name = "reached_agent", type = "boolean" },
    { name = "contained", type = "boolean" },
    { name = "bot_interactions", type = "bigint" },
    { name = "flow_seconds", type = "double" },
    { name = "queue_seconds", type = "double" },
    { name = "flows", type = "array<struct<name:string,type:string,exit_reason:string,transfer_type:string>>" },
    { name = "source", type = "string" },
    { name = "ingested_at", type = "string" },
  ]
  queries = {
    ava_containment    = "AVA containment by day and intent (verified conversations that reached self-service)"
    escalation_reasons = "Why conversations went to a person, by day, reason and route"
    flow_outcomes      = "How each flow ended: exit reason and transfer type"
  }
  curated_location = "s3://${aws_s3_bucket.lake.id}/curated/"
}

resource "aws_glue_catalog_database" "lake" {
  name        = local.glue_database
  description = "CareConnect ${var.deployment_name}: Lakehouse insight loop (module 11). Demo only."
}

resource "aws_glue_catalog_table" "conversations" {
  name          = local.glue_table
  database_name = aws_glue_catalog_database.lake.name
  description   = "One row per Genesys Cloud conversation: IDs, outcomes and counts only (no message text or contact details)."
  table_type    = "EXTERNAL_TABLE"

  parameters = {
    "classification"       = "json"
    "projection.enabled"   = "true"
    "projection.dt.type"   = "date"
    "projection.dt.format" = "yyyy-MM-dd"
    # Every day the lake keeps (curated retention), plus one so the oldest kept day stays visible.
    "projection.dt.range"         = "NOW-${var.insights_curated_retention_days + 1}DAYS,NOW"
    "projection.dt.interval"      = "1"
    "projection.dt.interval.unit" = "DAYS"
    "storage.location.template"   = "${local.curated_location}dt=$${dt}/"
  }

  partition_keys {
    name = "dt"
    type = "string"
  }

  storage_descriptor {
    location      = local.curated_location
    input_format  = "org.apache.hadoop.mapred.TextInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat"

    ser_de_info {
      serialization_library = "org.openx.data.jsonserde.JsonSerDe"
      parameters            = { "ignore.malformed.json" = "true" }
    }

    dynamic "columns" {
      for_each = local.columns
      content {
        name = columns.value.name
        type = columns.value.type
      }
    }
  }
}

resource "aws_athena_workgroup" "lake" {
  name          = local.prefix
  description   = "CareConnect ${var.deployment_name}: ready-made queries for the Lakehouse insight loop. Demo only."
  force_destroy = true # demo-only: teardown removes query history

  configuration {
    enforce_workgroup_configuration    = true
    publish_cloudwatch_metrics_enabled = false
    bytes_scanned_cutoff_per_query     = 1073741824 # 1 GB: a demo guard against a runaway query

    result_configuration {
      output_location = "s3://${aws_s3_bucket.lake.id}/results/"
      encryption_configuration {
        encryption_option = "SSE_KMS"
        kms_key_arn       = aws_kms_key.lake.arn
      }
    }
  }
}

resource "aws_athena_named_query" "ready_made" {
  for_each    = local.queries
  name        = "CareConnect ${replace(each.key, "_", " ")} (${var.deployment_name})"
  description = each.value
  workgroup   = aws_athena_workgroup.lake.id
  database    = aws_glue_catalog_database.lake.name
  query       = templatefile("${path.module}/queries/${each.key}.sql", { database = aws_glue_catalog_database.lake.name, table = aws_glue_catalog_table.conversations.name })
}
