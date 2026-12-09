data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  module     = "09-agent-app"
  prefix     = "careconnect-${var.deployment_name}-09"
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition
  region     = data.aws_region.current.region

  # Genesys Cloud region -> domain. Must match DOMAINS in
  # shared/python/careconnect_lib/genesys.py (scripts/tests/test_region_maps.py).
  regions = {
    "us-east-1"      = { domain = "mypurecloud.com" }
    "us-east-2"      = { domain = "use2.us-gov-pure.cloud" }
    "us-west-2"      = { domain = "usw2.pure.cloud" }
    "ca-central-1"   = { domain = "cac1.pure.cloud" }
    "sa-east-1"      = { domain = "sae1.pure.cloud" }
    "eu-west-1"      = { domain = "mypurecloud.ie" }
    "eu-west-2"      = { domain = "euw2.pure.cloud" }
    "eu-central-1"   = { domain = "mypurecloud.de" }
    "eu-central-2"   = { domain = "euc2.pure.cloud" }
    "ap-south-1"     = { domain = "aps1.pure.cloud" }
    "ap-northeast-1" = { domain = "mypurecloud.jp" }
    "ap-northeast-2" = { domain = "apne2.pure.cloud" }
    "ap-northeast-3" = { domain = "apne3.pure.cloud" }
    "ap-southeast-2" = { domain = "mypurecloud.com.au" }
    "me-central-1"   = { domain = "mec1.pure.cloud" }
  }
  genesys_domain = local.regions[var.genesys_region].domain

  # ------------------------------------------------------------ other modules' outputs (SSM)
  # The data sources mark every value sensitive; these are names, ARNs, IDs and labels.
  outputs_of = {
    for m, d in data.aws_ssm_parameters_by_path.deps : m => zipmap(
    [for n in d.names : reverse(split("/", n))[0]], nonsensitive(d.values))
  }
  ai_label  = lookup(local.outputs_of["12-governance"], "ai_label", "AI-generated")
  queue_ids = jsondecode(lookup(local.outputs_of["01-front-door"], "queue_ids", "{}"))
  # Each value takes its override variable when it's set (variables.tf, "other modules"),
  # else the other module's output, else this module's own stand-in (infra/standins.tf),
  # so 09 can be tried without modules 01, 06 and 07. Stand-ins depend only on these
  # lookups and variables: with the other modules deployed, none is created.
  frontdoor_queue_id  = lookup(local.queue_ids, var.widget_queue, "")
  standin_queue       = var.widget_queue_id == null && local.frontdoor_queue_id == ""
  standin_transcripts = var.transcripts == null && lookup(local.outputs_of["06-transcription-sentiment"], "transcript_table_name", "") == ""
  standin_assist      = var.assist == null && lookup(local.outputs_of["07-agent-assist"], "assist_table_name", "") == ""

  widget_queue_id = (var.widget_queue_id != null ? var.widget_queue_id
    : local.standin_queue ? genesyscloud_routing_queue.standin[0].id
  : local.frontdoor_queue_id)
  transcript_table_name = (var.transcripts != null ? var.transcripts.table_name
    : local.standin_transcripts ? aws_dynamodb_table.transcripts_standin[0].name
  : lookup(local.outputs_of["06-transcription-sentiment"], "transcript_table_name", ""))
  transcript_table_arn = (var.transcripts != null ? var.transcripts.table_arn
    : local.standin_transcripts ? aws_dynamodb_table.transcripts_standin[0].arn
  : lookup(local.outputs_of["06-transcription-sentiment"], "transcript_table_arn", ""))
  transcript_kms_key_arn = (var.transcripts != null ? var.transcripts.kms_key_arn
    : local.standin_transcripts ? aws_kms_key.app.arn
  : lookup(local.outputs_of["06-transcription-sentiment"], "transcript_kms_key_arn", ""))
  insights_bus_name = (var.transcripts != null ? var.transcripts.bus_name
    : local.standin_transcripts ? aws_cloudwatch_event_bus.insights_standin[0].name
  : lookup(local.outputs_of["06-transcription-sentiment"], "insights_bus_name", ""))
  assist_table_name = (var.assist != null ? var.assist.table_name
    : local.standin_assist ? aws_dynamodb_table.assist_standin[0].name
  : lookup(local.outputs_of["07-agent-assist"], "assist_table_name", ""))
  assist_table_arn = (var.assist != null ? var.assist.table_arn
    : local.standin_assist ? aws_dynamodb_table.assist_standin[0].arn
  : lookup(local.outputs_of["07-agent-assist"], "assist_table_arn", ""))
  assist_kms_key_arn = (var.assist != null ? var.assist.kms_key_arn
    : local.standin_assist ? aws_kms_key.app.arn
  : lookup(local.outputs_of["07-agent-assist"], "assist_kms_key_arn", ""))
  assist_bus_name = (var.assist != null ? var.assist.bus_name
    : local.standin_assist ? aws_cloudwatch_event_bus.assist_standin[0].name
  : lookup(local.outputs_of["07-agent-assist"], "assist_bus_name", ""))

  # ------------------------------------------------------------ what the functions read
  stage_name          = "live"
  management_endpoint = "https://${aws_apigatewayv2_api.socket.id}.execute-api.${local.region}.amazonaws.com/${local.stage_name}"
  app_config = jsonencode({
    connections_table   = aws_dynamodb_table.connections.name
    transcript_table    = local.transcript_table_name
    assist_table        = local.assist_table_name
    management_endpoint = local.management_endpoint
    genesys_api_domain  = local.genesys_domain
  })
}

data "aws_ssm_parameters_by_path" "deps" {
  for_each = toset(["12-governance", "01-front-door", "06-transcription-sentiment", "07-agent-assist"])
  path     = "/careconnect/${var.deployment_name}/${each.key}"
}

resource "terraform_data" "checks" {
  input = local.account_id

  lifecycle {
    precondition {
      condition     = var.aws_account_id == null || var.aws_account_id == local.account_id
      error_message = "Your AWS credentials point at a different account than aws_account_id."
    }
    precondition {
      condition     = contains(keys(local.regions), var.genesys_region)
      error_message = "genesys_region isn't a Genesys Cloud region this module knows."
    }
    precondition {
      condition     = fileexists("${path.module}/../web/dist/index.html")
      error_message = "The app isn't built. Run `npm ci && npm run build` in modules/09-agent-app/web (Node 22) before apply."
    }
  }
}
