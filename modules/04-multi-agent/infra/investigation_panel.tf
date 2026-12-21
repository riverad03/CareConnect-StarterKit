# ----------------------------------------------------------------- the review panel in the Genesys Cloud workspace
#
# A prior authorization specialist who accepts the patient's chat sees this panel next to it: the review for that chat, the evidence, the
# decision buttons, and the fixed wording to send to the patient. Created only when investigation_enabled is true. The code is web/ (React).
#
# Where Genesys Cloud and AWS meet here:
#   - an Interaction Widget (a client app) that Genesys Cloud shows beside a web messaging chat in ONE queue, to ONE group of people;
#   - an OAuth client the panel signs the specialist in with (Authorization Code with PKCE, no secret in the browser);
#   - an EventBridge integration that tells this module when the patient's chat ends, so a review still open then gets its workitem.
# The page is static files on S3 behind CloudFront (the default *.cloudfront.net domain gives the HTTPS Genesys Cloud needs).
locals {
  panel_dist_dir   = "${path.module}/../web/dist"
  panel_dist_files = local.inv ? fileset(local.panel_dist_dir, "**") : toset([])
  panel_types = {
    html = "text/html; charset=utf-8", js = "text/javascript; charset=utf-8", css = "text/css; charset=utf-8",
    json = "application/json", svg = "image/svg+xml", png = "image/png", ico = "image/x-icon", map = "application/json",
  }
  panel_url = local.inv ? "https://${aws_cloudfront_distribution.panel[0].domain_name}/index.html" : "-"
  # config.json: the same build serves every deployment. Wording comes from the scenario pack, never from the panel's code.
  panel_config = local.inv ? jsonencode({
    review_api_url  = aws_apigatewayv2_api.reviews[0].api_endpoint
    oauth_client_id = genesyscloud_oauth_client.panel[0].id
    genesys_domain  = lookup(local.genesys_domains, coalesce(var.genesys_region, "us-east-1"), "")
    text            = var.investigation_scenario.panel
  }) : "{}"
  # Genesys Cloud's login and API domain for each region (the same list as the shared helper's DOMAINS).
  genesys_domains = {
    "us-east-1"      = "mypurecloud.com", "us-east-2" = "use2.us-gov-pure.cloud", "us-west-2" = "usw2.pure.cloud", "ca-central-1" = "cac1.pure.cloud",
    "sa-east-1"      = "sae1.pure.cloud", "eu-west-1" = "mypurecloud.ie", "eu-west-2" = "euw2.pure.cloud", "eu-central-1" = "mypurecloud.de",
    "eu-central-2"   = "euc2.pure.cloud", "ap-southeast-2" = "mypurecloud.com.au", "ap-northeast-1" = "mypurecloud.jp", "ap-northeast-2" = "apne2.pure.cloud",
    "ap-northeast-3" = "apne3.pure.cloud", "ap-south-1" = "aps1.pure.cloud", "me-central-1" = "mec1.pure.cloud",
  }
  # Who sees the panel: the listed people, plus the preferred agent when one is set.
  panel_member_ids = distinct(concat(var.investigation_panel_member_ids, var.investigation_reviewer_user_id == null ? [] : [var.investigation_reviewer_user_id]))
}
# ----------------------------------------------------------------- the panel's own key, bucket and CDN
data "aws_iam_policy_document" "panel_kms" {
  count = local.inv ? 1 : 0
  #checkov:skip=CKV_AWS_111:Key policy. Resource "*" in a key policy means this key only.
  #checkov:skip=CKV_AWS_356:Key policy. Resource "*" in a key policy means this key only.
  #checkov:skip=CKV_AWS_109:Key policy. Account-root administration is the AWS-recommended default; IAM still decides who.
  statement {
    sid       = "AccountAdministersKey"
    effect    = "Allow"
    resources = ["*"]
    actions = [
      "kms:CancelKeyDeletion", "kms:CreateAlias", "kms:CreateGrant", "kms:Decrypt", "kms:DeleteAlias",
      "kms:DescribeKey", "kms:DisableKey", "kms:DisableKeyRotation", "kms:EnableKey", "kms:EnableKeyRotation",
      "kms:Encrypt", "kms:GenerateDataKey", "kms:GenerateDataKeyWithoutPlaintext", "kms:GetKeyPolicy",
      "kms:GetKeyRotationStatus", "kms:ListAliases", "kms:ListGrants", "kms:ListKeyPolicies",
      "kms:ListResourceTags", "kms:PutKeyPolicy", "kms:ReEncryptFrom", "kms:ReEncryptTo", "kms:RetireGrant",
      "kms:RevokeGrant", "kms:RotateKeyOnDemand", "kms:ScheduleKeyDeletion", "kms:TagResource",
      "kms:UntagResource", "kms:UpdateAlias", "kms:UpdateKeyDescription",
    ]
    principals {
      type        = "AWS"
      identifiers = ["arn:${local.partition}:iam::${local.account_id}:root"]
    }
  }
  # CloudFront reads the panel's files from the encrypted bucket (origin access control).
  statement {
    sid       = "CloudFrontReadsThePanelFiles"
    effect    = "Allow"
    resources = ["*"]
    actions   = ["kms:Decrypt"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${local.partition}:cloudfront::${local.account_id}:distribution/*"]
    }
  }
}
resource "aws_kms_key" "panel" {
  count                   = local.inv ? 1 : 0
  description             = "CareConnect ${var.deployment_name} 04-multi-agent (review panel files)"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  policy                  = data.aws_iam_policy_document.panel_kms[0].json
}
resource "aws_kms_alias" "panel" {
  count         = local.inv ? 1 : 0
  name          = "alias/${local.prefix}-panel"
  target_key_id = aws_kms_key.panel[0].key_id
}
resource "aws_s3_bucket" "panel" {
  #checkov:skip=CKV_AWS_18:Demo-only. Access logging for the panel bucket would need another bucket.
  #checkov:skip=CKV_AWS_21:Demo-only. The panel is rebuilt from git; versioning would only keep stale builds.
  #checkov:skip=CKV_AWS_144:Demo-only. No cross-Region replication.
  #checkov:skip=CKV2_AWS_62:No event notifications needed.
  #checkov:skip=CKV2_AWS_61:Demo-only. Files are replaced on each deploy and deleted at teardown.
  count         = local.inv ? 1 : 0
  bucket        = "${local.prefix}-panel-${local.account_id}"
  force_destroy = true # demo-only: teardown removes the build too
}
resource "aws_s3_bucket_public_access_block" "panel" {
  count                   = local.inv ? 1 : 0
  bucket                  = aws_s3_bucket.panel[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_ownership_controls" "panel" {
  count  = local.inv ? 1 : 0
  bucket = aws_s3_bucket.panel[0].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "panel" {
  count  = local.inv ? 1 : 0
  bucket = aws_s3_bucket.panel[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.panel[0].arn
    }
    bucket_key_enabled = true
  }
}
resource "aws_s3_object" "panel_dist" {
  for_each     = local.panel_dist_files
  bucket       = aws_s3_bucket.panel[0].id
  key          = each.value
  source       = "${local.panel_dist_dir}/${each.value}"
  source_hash  = filemd5("${local.panel_dist_dir}/${each.value}")
  content_type = lookup(local.panel_types, reverse(split(".", each.value))[0], "application/octet-stream")
  depends_on   = [aws_s3_bucket_server_side_encryption_configuration.panel, terraform_data.checks]
}
resource "aws_s3_object" "panel_config" {
  count        = local.inv ? 1 : 0
  bucket       = aws_s3_bucket.panel[0].id
  key          = "config.json"
  content      = local.panel_config
  content_type = "application/json"
  depends_on   = [aws_s3_bucket_server_side_encryption_configuration.panel]
}
resource "aws_cloudfront_origin_access_control" "panel" {
  count                             = local.inv ? 1 : 0
  name                              = "${local.prefix}-panel"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}
data "aws_cloudfront_cache_policy" "panel_optimized" {
  count = local.inv ? 1 : 0
  name  = "Managed-CachingOptimized"
}
data "aws_cloudfront_cache_policy" "panel_disabled" {
  count = local.inv ? 1 : 0
  name  = "Managed-CachingDisabled"
}
# Security headers. No X-Frame-Options: the panel must be framed, but only by the Genesys Cloud workspace (frame-ancestors). The review API
# is named by its API Gateway host pattern for this Region, not by its address, because the API's CORS rule names this distribution.
resource "aws_cloudfront_response_headers_policy" "panel" {
  count = local.inv ? 1 : 0
  name  = "${local.prefix}-panel"
  security_headers_config {
    content_security_policy {
      override = true
      content_security_policy = join("; ", [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self' https://*.execute-api.${local.region}.amazonaws.com https://api.${local.panel_genesys_domain} https://login.${local.panel_genesys_domain}",
        "frame-ancestors https://apps.${local.panel_genesys_domain}",
        "base-uri 'none'",
        "form-action 'none'",
        "object-src 'none'",
      ])
    }
    strict_transport_security {
      override                   = true
      access_control_max_age_sec = 31536000
      include_subdomains         = false
    }
    content_type_options {
      override = true
    }
    referrer_policy {
      override        = true
      referrer_policy = "no-referrer"
    }
  }
}
locals {
  panel_genesys_domain = lookup(local.genesys_domains, coalesce(var.genesys_region, "us-east-1"), "")
}
resource "aws_cloudfront_distribution" "panel" {
  #checkov:skip=CKV_AWS_86:Demo-only. CloudFront access logs would need a logging bucket.
  #checkov:skip=CKV_AWS_68:Demo-only. A WAF web ACL costs about $5 a month idle; the panel is static and every call it makes checks the caller's token.
  #checkov:skip=CKV_AWS_174:The default CloudFront certificate (no custom domain) sets the TLS policy.
  #checkov:skip=CKV2_AWS_42:Demo-only. A custom certificate needs a domain, which CareConnect doesn't require.
  #checkov:skip=CKV2_AWS_47:Demo-only. See CKV_AWS_68.
  #checkov:skip=CKV_AWS_310:A single S3 origin; no failover needed for a demo.
  #checkov:skip=CKV_AWS_374:Demo-only. No geo restriction.
  count               = local.inv ? 1 : 0
  enabled             = true
  comment             = "CareConnect ${var.deployment_name} review panel (demo)"
  default_root_object = "index.html"
  price_class         = "PriceClass_100"
  http_version        = "http2and3"
  origin {
    domain_name              = aws_s3_bucket.panel[0].bucket_regional_domain_name
    origin_id                = "panel"
    origin_access_control_id = aws_cloudfront_origin_access_control.panel[0].id
  }
  default_cache_behavior {
    target_origin_id           = "panel"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.panel_optimized[0].id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.panel[0].id
  }
  # index.html and config.json change on each deploy: never cached.
  dynamic "ordered_cache_behavior" {
    for_each = ["/index.html", "/config.json"]
    content {
      path_pattern               = ordered_cache_behavior.value
      target_origin_id           = "panel"
      viewer_protocol_policy     = "redirect-to-https"
      allowed_methods            = ["GET", "HEAD"]
      cached_methods             = ["GET", "HEAD"]
      compress                   = true
      cache_policy_id            = data.aws_cloudfront_cache_policy.panel_disabled[0].id
      response_headers_policy_id = aws_cloudfront_response_headers_policy.panel[0].id
    }
  }
  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }
  viewer_certificate {
    cloudfront_default_certificate = true
  }
}
data "aws_iam_policy_document" "panel_bucket" {
  count = local.inv ? 1 : 0
  statement {
    sid       = "CloudFrontReadsThroughOac"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.panel[0].arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.panel[0].arn]
    }
  }
  statement {
    sid       = "HttpsOnly"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.panel[0].arn, "${aws_s3_bucket.panel[0].arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}
resource "aws_s3_bucket_policy" "panel" {
  count      = local.inv ? 1 : 0
  bucket     = aws_s3_bucket.panel[0].id
  policy     = data.aws_iam_policy_document.panel_bucket[0].json
  depends_on = [aws_s3_bucket_public_access_block.panel]
}
# ----------------------------------------------------------------- Genesys Cloud: sign-in client, group, widget
# The panel signs the specialist in itself (a popup), so it needs no secret: Authorization Code with PKCE. The token it gets is the
# specialist's own, and the review API checks it with Genesys Cloud on every call.
resource "genesyscloud_oauth_client" "panel" {
  count                    = local.inv ? 1 : 0
  name                     = "CareConnect review panel (${var.deployment_name})"
  description              = "CareConnect ${var.deployment_name} module 04: specialists sign in to the review panel (PKCE). Demo only."
  authorized_grant_type    = "CODE"
  registered_redirect_uris = [local.panel_url]
  # conversations: read the chat and send the fixed wording into it. workitems:readonly: the review API reads the workitem the panel is open on with
  # the specialist's own token (GET /api/v2/taskmanagement/workitems/{id}); the scope only lets that token be used for reading.
  scopes     = ["authorization:readonly", "users:readonly", "conversations", "workitems:readonly"]
  depends_on = [terraform_data.checks]
}
# Who sees the panel. Genesys Cloud hides an Interaction Widget from everyone when no group is set, so the module creates one. The group
# only decides who SEES the panel: the reviewer role (checked by the review API on every call) decides who may read or decide a review.
resource "genesyscloud_group" "panel" {
  count         = local.inv ? 1 : 0
  name          = "CareConnect review panel (${var.deployment_name})"
  description   = "CareConnect ${var.deployment_name}: specialists who see the review panel next to a chat in the review queue. Demo only."
  type          = "official"
  visibility    = "members"
  rules_visible = false
  member_ids    = local.panel_member_ids
  owner_ids     = local.panel_member_ids
}
# The widget needs the queue's ID, read from module 01 at plan time (as the worktype does). Without module 01 there is no queue to filter on, and a
# widget with no queue filter would open beside every chat in the org, so none is created: apply this module again after module 01.
#
# Two Interaction Widgets, one panel build. The integration type's properties (GET /api/v2/integrations/types/embedded-client-app-interaction-widget/
# configschemas/properties): `communicationTypeFilter` limits the widget to a comma-separated list of communication types, and "none" hides it for all
# of them; `enableWorkitemFilter: true` shows it in workitems that also match the other filters (the queue). So the chat widget keeps its filters and
# says no to workitems, and the workitem widget says "none" to every chat type and yes to workitems, in the same queue. Two widgets (instead of one
# with both) so the panel knows which kind of ID it was given: the chat widget passes conversationId, the workitem widget passes workitemId.
resource "genesyscloud_integration" "panel_widget" {
  count            = local.inv && local.escalation_queue_id != null ? 1 : 0
  intended_state   = "ENABLED"
  integration_type = "embedded-client-app-interaction-widget"
  config {
    name = "CareConnect review panel (${var.deployment_name})"
    properties = jsonencode({
      # Genesys Cloud fills the {{...}} placeholders for each interaction.
      url                     = "${local.panel_url}?conversationId={{gcConversationId}}&gcHostOrigin={{gcHostOrigin}}&gcTargetEnv={{gcTargetEnv}}&gcLangTag={{gcLangTag}}"
      sandbox                 = "allow-scripts,allow-same-origin,allow-forms,allow-modals,allow-popups"
      permissions             = "clipboard-write"
      groups                  = [genesyscloud_group.panel[0].id]
      queueIdFilterList       = [local.escalation_queue_id]
      communicationTypeFilter = "webmessaging" # the web chat (the filter has no value called "message")
      enableWorkitemFilter    = false
    })
    advanced = jsonencode({})
    notes    = "CareConnect ${var.deployment_name} module 04. Demo only."
  }
  depends_on = [aws_s3_object.panel_dist, aws_s3_object.panel_config]
}
# The same panel on a workitem in the review queue (the patient is no longer in a chat). A workitem's ID is its conversation ID in Genesys Cloud's
# placeholders, so {{gcConversationId}} carries it; the panel sends it to GET /reviews/by-workitem/{workitemId}.
resource "genesyscloud_integration" "panel_widget_workitem" {
  count            = local.inv && local.escalation_queue_id != null ? 1 : 0
  intended_state   = "ENABLED"
  integration_type = "embedded-client-app-interaction-widget"
  config {
    name = "CareConnect review panel for workitems (${var.deployment_name})"
    properties = jsonencode({
      url                     = "${local.panel_url}?workitemId={{gcConversationId}}&gcHostOrigin={{gcHostOrigin}}&gcTargetEnv={{gcTargetEnv}}&gcLangTag={{gcLangTag}}"
      sandbox                 = "allow-scripts,allow-same-origin,allow-forms,allow-modals,allow-popups"
      permissions             = "clipboard-write"
      groups                  = [genesyscloud_group.panel[0].id]
      queueIdFilterList       = [local.escalation_queue_id]
      communicationTypeFilter = "none" # no chat, call or email: workitems only
      enableWorkitemFilter    = true
    })
    advanced = jsonencode({})
    notes    = "CareConnect ${var.deployment_name} module 04. Demo only."
  }
  depends_on = [aws_s3_object.panel_dist, aws_s3_object.panel_config]
}
# ----------------------------------------------------------------- Genesys Cloud -> AWS: the patient's chat ended
# A review that is still open when the patient's chat ends gets its workitem then (not before: while the chat is live the specialist has the
# review in the panel). The Amazon EventBridge integration publishes ONE topic, the customer's end of a conversation, to a partner event
# source in this account; the rule below trims each event to the conversation ID and calls the chat-end function. The function ignores a
# conversation it has no link for, so the org's other chats do nothing.
locals {
  chat_event_suffix = "${local.prefix}-chat-events"
  chat_event_source = local.inv ? "aws.partner/genesys.com/cloud/${var.genesys_org_id}/${local.chat_event_suffix}" : ""
}
resource "genesyscloud_integration" "chat_events" {
  count            = local.inv ? 1 : 0
  intended_state   = "ENABLED"
  integration_type = "amazon-eventbridge-source"
  config {
    name = "CareConnect chat end (${var.deployment_name})"
    properties = jsonencode({
      awsAccountId      = local.account_id
      awsAccountRegion  = local.region
      eventSourceSuffix = local.chat_event_suffix
      eventFilter       = ["v2.detail.events.conversation.{id}.customer.end"]
    })
    advanced = jsonencode({})
    notes    = "CareConnect ${var.deployment_name} module 04. Demo only."
  }
}
# Genesys Cloud creates the partner event source a few seconds after the integration is enabled. Wait for it, then associate a bus.
resource "terraform_data" "wait_for_chat_event_source" {
  count            = local.inv ? 1 : 0
  triggers_replace = [genesyscloud_integration.chat_events[0].id]
  provisioner "local-exec" {
    interpreter = ["bash", "-c"]
    environment = { SOURCE_NAME = local.chat_event_source, AWS_REGION = local.region }
    command     = <<-EOT
      for i in $(seq 1 36); do
        state=$(aws events describe-event-source --name "$SOURCE_NAME" --region "$AWS_REGION" --query State --output text 2>/dev/null)
        if [ "$state" = "PENDING" ] || [ "$state" = "ACTIVE" ]; then echo "partner event source is $state"; exit 0; fi
        sleep 5
      done
      echo "partner event source $SOURCE_NAME didn't appear; check the integration in Genesys Cloud" >&2
      exit 1
    EOT
  }
}
resource "aws_cloudwatch_event_bus" "chat_events" {
  #checkov:skip=CKV_AWS_389:Partner event bus. The rule trims each event to a conversation ID before any code runs; a CMK on the bus is optional hardening.
  count             = local.inv ? 1 : 0
  name              = local.chat_event_source
  event_source_name = local.chat_event_source
  depends_on        = [terraform_data.wait_for_chat_event_source]
}
resource "aws_cloudwatch_event_rule" "chat_end" {
  count          = local.inv ? 1 : 0
  name           = "${local.prefix}-chat-end"
  description    = "CareConnect: the patient's side of a chat ended"
  event_bus_name = aws_cloudwatch_event_bus.chat_events[0].name
  event_pattern = jsonencode({
    source        = [{ prefix = "aws.partner/genesys.com/cloud/" }]
    "detail-type" = ["v2.detail.events.conversation.{id}.customer.end"]
  })
}
resource "aws_cloudwatch_event_target" "chat_end" {
  count          = local.inv ? 1 : 0
  rule           = aws_cloudwatch_event_rule.chat_end[0].name
  event_bus_name = aws_cloudwatch_event_bus.chat_events[0].name
  target_id      = "chatend"
  arn            = aws_lambda_function.investigation["chatend"].arn
  # Only the conversation ID reaches the function: nothing else in the event (names, numbers, addresses) leaves the bus.
  input_transformer {
    input_paths    = { conversation_id = "$.detail.eventBody.conversationId" }
    input_template = "{\"conversation_id\": <conversation_id>}"
  }
  retry_policy {
    maximum_event_age_in_seconds = 3600
    maximum_retry_attempts       = 10
  }
}
resource "aws_lambda_permission" "chat_end" {
  count         = local.inv ? 1 : 0
  statement_id  = "AllowEventBridgeChatEnd"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.investigation["chatend"].function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.chat_end[0].arn
}
