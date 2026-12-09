# ----------------------------------------------------------------- the app, on S3 behind CloudFront
#
# CloudFront's default *.cloudfront.net domain gives HTTPS, which Genesys Cloud
# needs for embedded apps: no domain or certificate to buy. The bucket is
# private and readable only through this distribution.

locals {
  dist_dir   = "${path.module}/../web/dist"
  dist_files = fileset(local.dist_dir, "**")
  content_types = {
    html = "text/html; charset=utf-8", js = "text/javascript; charset=utf-8", css = "text/css; charset=utf-8",
    json = "application/json", svg = "image/svg+xml", png = "image/png", ico = "image/x-icon", map = "application/json",
  }
  websocket_url = "${aws_apigatewayv2_api.socket.api_endpoint}/${aws_apigatewayv2_stage.live.name}"
  app_url       = "https://${aws_cloudfront_distribution.app.domain_name}/index.html"

  # config.json: the same build serves every deployment.
  browser_config = jsonencode({
    websocket_url    = local.websocket_url
    oauth_client_id  = genesyscloud_oauth_client.app.id
    genesys_domain   = local.genesys_domain
    ai_label         = local.ai_label
    text             = var.app_text
    summary_sections = var.summary_sections
  })
}

resource "aws_s3_bucket" "app" {
  #checkov:skip=CKV_AWS_18:Demo-only. Access logging for the app bucket would need another bucket.
  #checkov:skip=CKV_AWS_21:Demo-only. The app is rebuilt from git; versioning would only keep stale builds.
  #checkov:skip=CKV_AWS_144:Demo-only. No cross-Region replication.
  #checkov:skip=CKV2_AWS_62:No event notifications needed.
  #checkov:skip=CKV2_AWS_61:Demo-only. Files are replaced on each deploy and deleted at teardown.
  bucket        = "${local.prefix}-app-${local.account_id}"
  force_destroy = true # demo-only: teardown removes the build too
}

resource "aws_s3_bucket_public_access_block" "app" {
  bucket                  = aws_s3_bucket.app.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "app" {
  bucket = aws_s3_bucket.app.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "app" {
  bucket = aws_s3_bucket.app.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.app.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_object" "dist" {
  for_each     = local.dist_files
  bucket       = aws_s3_bucket.app.id
  key          = each.value
  source       = "${local.dist_dir}/${each.value}"
  source_hash  = filemd5("${local.dist_dir}/${each.value}")
  content_type = lookup(local.content_types, reverse(split(".", each.value))[0], "application/octet-stream")
  depends_on   = [aws_s3_bucket_server_side_encryption_configuration.app, terraform_data.checks]
}

resource "aws_s3_object" "config" {
  bucket       = aws_s3_bucket.app.id
  key          = "config.json"
  content      = local.browser_config
  content_type = "application/json"
  depends_on   = [aws_s3_bucket_server_side_encryption_configuration.app]
}

resource "aws_cloudfront_origin_access_control" "app" {
  name                              = "${local.prefix}-app"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

data "aws_cloudfront_cache_policy" "optimized" {
  name = "Managed-CachingOptimized"
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled"
}

# Security headers. No X-Frame-Options: the app must be framed, but only by
# the Genesys Cloud workspace (frame-ancestors).
resource "aws_cloudfront_response_headers_policy" "app" {
  name = "${local.prefix}-app"

  security_headers_config {
    content_security_policy {
      override = true
      content_security_policy = join("; ", [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src 'self' ${replace(aws_apigatewayv2_api.socket.api_endpoint, "/^wss:/", "wss:")} https://api.${local.genesys_domain} https://login.${local.genesys_domain}",
        "frame-ancestors https://apps.${local.genesys_domain}",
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

resource "aws_cloudfront_distribution" "app" {
  #checkov:skip=CKV_AWS_86:Demo-only. CloudFront access logs would need a logging bucket.
  #checkov:skip=CKV_AWS_68:Demo-only. A WAF web ACL costs about $5 a month idle; the app is static and the WebSocket checks every subscriber.
  #checkov:skip=CKV_AWS_174:The default CloudFront certificate (no custom domain) sets the TLS policy.
  #checkov:skip=CKV2_AWS_42:Demo-only. A custom certificate needs a domain, which CareConnect doesn't require.
  #checkov:skip=CKV2_AWS_47:Demo-only. See CKV_AWS_68.
  #checkov:skip=CKV_AWS_310:A single S3 origin; no failover needed for a demo.
  #checkov:skip=CKV_AWS_374:Demo-only. No geo restriction.
  enabled             = true
  comment             = "CareConnect ${var.deployment_name} agent app (demo)"
  default_root_object = "index.html"
  price_class         = "PriceClass_100"
  http_version        = "http2and3"

  origin {
    domain_name              = aws_s3_bucket.app.bucket_regional_domain_name
    origin_id                = "app"
    origin_access_control_id = aws_cloudfront_origin_access_control.app.id
  }

  default_cache_behavior {
    target_origin_id           = "app"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = aws_cloudfront_response_headers_policy.app.id
  }

  # index.html and config.json change on each deploy: never cached.
  dynamic "ordered_cache_behavior" {
    for_each = ["/index.html", "/config.json"]
    content {
      path_pattern               = ordered_cache_behavior.value
      target_origin_id           = "app"
      viewer_protocol_policy     = "redirect-to-https"
      allowed_methods            = ["GET", "HEAD"]
      cached_methods             = ["GET", "HEAD"]
      compress                   = true
      cache_policy_id            = data.aws_cloudfront_cache_policy.disabled.id
      response_headers_policy_id = aws_cloudfront_response_headers_policy.app.id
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

data "aws_iam_policy_document" "app_bucket" {
  statement {
    sid       = "CloudFrontReadsThroughOac"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.app.arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.app.arn]
    }
  }
  statement {
    sid       = "HttpsOnly"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.app.arn, "${aws_s3_bucket.app.arn}/*"]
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

resource "aws_s3_bucket_policy" "app" {
  bucket     = aws_s3_bucket.app.id
  policy     = data.aws_iam_policy_document.app_bucket.json
  depends_on = [aws_s3_bucket_public_access_block.app]
}
