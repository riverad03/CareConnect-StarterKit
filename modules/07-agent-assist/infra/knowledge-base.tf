# ----------------------------------------------------------------- knowledge base
#
# Scenario documents -> S3 bucket -> Bedrock Knowledge Bases (Titan Text
# Embeddings V2) -> S3 Vectors index. S3 Vectors has no minimum cost: at rest
# you pay only for the few kilobytes stored.

locals {
  vector_bucket_name = "${local.prefix}-kb-vectors"
  index_name         = "procedures"
  documents_hash     = sha256(jsonencode(var.kb_documents))
}

# --- documents (fictional demo content from the scenario pack)

resource "aws_s3_bucket" "documents" {
  #checkov:skip=CKV_AWS_18:Demo-only. Access logging for the documents bucket would need another bucket.
  #checkov:skip=CKV_AWS_21:Demo-only. The documents come from the scenario pack in git; versioning would only keep stale copies.
  #checkov:skip=CKV_AWS_144:Demo-only. No cross-Region replication.
  #checkov:skip=CKV2_AWS_62:No event notifications needed; the deploy starts the ingestion job.
  #checkov:skip=CKV2_AWS_61:Demo-only. Objects are replaced on each deploy and deleted at teardown.
  bucket        = "${local.prefix}-kb-${local.account_id}"
  force_destroy = true # demo-only: teardown removes the documents too
}

resource "aws_s3_bucket_public_access_block" "documents" {
  bucket                  = aws_s3_bucket.documents.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "documents" {
  bucket = aws_s3_bucket.documents.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.assist.arn
    }
    bucket_key_enabled = true
  }
}

# One Markdown file per document, plus a metadata sidecar so every retrieved
# passage carries its doc_id and title (the "source" shown to the nurse).
resource "aws_s3_object" "document" {
  for_each     = { for d in var.kb_documents : d.doc_id => d }
  bucket       = aws_s3_bucket.documents.id
  key          = "${each.key}.md"
  content      = "# ${each.value.title}\n\n${each.value.body}"
  content_type = "text/markdown"
  depends_on   = [aws_s3_bucket_server_side_encryption_configuration.documents]
}

resource "aws_s3_object" "document_metadata" {
  for_each     = { for d in var.kb_documents : d.doc_id => d }
  bucket       = aws_s3_bucket.documents.id
  key          = "${each.key}.md.metadata.json"
  content      = jsonencode({ metadataAttributes = { doc_id = each.key, title = each.value.title } })
  content_type = "application/json"
  depends_on   = [aws_s3_bucket_server_side_encryption_configuration.documents]
}

# --- vectors

resource "aws_s3vectors_vector_bucket" "kb" {
  vector_bucket_name = local.vector_bucket_name
  force_destroy      = true # demo-only

  encryption_configuration {
    sse_type    = "aws:kms"
    kms_key_arn = aws_kms_key.assist.arn
  }
}

resource "aws_s3vectors_index" "kb" {
  vector_bucket_name = aws_s3vectors_vector_bucket.kb.vector_bucket_name
  index_name         = local.index_name
  data_type          = "float32"
  dimension          = var.embedding_dimensions
  distance_metric    = "cosine"

  # Bedrock stores the chunk text and its own metadata here; they can't be filter keys.
  metadata_configuration {
    non_filterable_metadata_keys = ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"]
  }
}

# --- the knowledge base and its service role

data "aws_iam_policy_document" "kb_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${local.partition}:bedrock:${local.region}:${local.account_id}:knowledge-base/*"]
    }
  }
}

resource "aws_iam_role" "kb" {
  name               = "${local.prefix}-kb"
  assume_role_policy = data.aws_iam_policy_document.kb_trust.json
}

data "aws_iam_policy_document" "kb" {
  # Embedding only: the knowledge base turns procedure documents (no patient
  # data) and search queries into vectors. Guardrails don't apply to embedding
  # models; generation always goes through module 12's guardrail (iam.tf).
  statement {
    sid       = "KnowledgeBaseEmbeddings"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel"]
    resources = [local.embedding_model_arn]
  }
  statement {
    sid       = "ReadDocuments"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.documents.arn]
  }
  statement {
    sid       = "ReadDocumentObjects"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.documents.arn}/*"]
  }
  statement {
    sid       = "WriteVectors"
    effect    = "Allow"
    actions   = ["s3vectors:PutVectors", "s3vectors:GetVectors", "s3vectors:DeleteVectors", "s3vectors:QueryVectors", "s3vectors:ListVectors", "s3vectors:GetIndex"]
    resources = [aws_s3vectors_index.kb.index_arn]
  }
  statement {
    sid       = "UseKeyForDocumentsVectorsAndIngestion"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    resources = [aws_kms_key.assist.arn]
  }
}

resource "aws_iam_role_policy" "kb" {
  name   = "knowledge-base"
  role   = aws_iam_role.kb.id
  policy = data.aws_iam_policy_document.kb.json
}

resource "aws_bedrockagent_knowledge_base" "procedures" {
  name        = "${local.prefix}-procedures"
  description = "CareConnect ${var.deployment_name}: fictional nurse-line procedures for agent assist (demo content, not clinical guidance)"
  role_arn    = aws_iam_role.kb.arn

  knowledge_base_configuration {
    type = "VECTOR"
    vector_knowledge_base_configuration {
      embedding_model_arn = local.embedding_model_arn
      embedding_model_configuration {
        bedrock_embedding_model_configuration {
          dimensions          = var.embedding_dimensions
          embedding_data_type = "FLOAT32"
        }
      }
    }
  }

  storage_configuration {
    type = "S3_VECTORS"
    s3_vectors_configuration {
      index_arn = aws_s3vectors_index.kb.index_arn
    }
  }

  depends_on = [aws_iam_role_policy.kb]
}

resource "aws_bedrockagent_data_source" "documents" {
  knowledge_base_id    = aws_bedrockagent_knowledge_base.procedures.id
  name                 = "${local.prefix}-documents"
  data_deletion_policy = "DELETE"

  data_source_configuration {
    type = "S3"
    s3_configuration {
      bucket_arn = aws_s3_bucket.documents.arn
    }
  }

  server_side_encryption_configuration {
    kms_key_arn = aws_kms_key.assist.arn
  }

  vector_ingestion_configuration {
    chunking_configuration {
      chunking_strategy = "FIXED_SIZE"
      fixed_size_chunking_configuration {
        max_tokens         = 300
        overlap_percentage = 15
      }
    }
  }
}

# Sync at deploy: start an ingestion job and wait for it (AWS CLI), and again
# whenever the documents change.
resource "terraform_data" "sync" {
  triggers_replace = [local.documents_hash, aws_bedrockagent_data_source.documents.data_source_id]

  provisioner "local-exec" {
    interpreter = ["bash", "-c"]
    environment = {
      KB_ID      = aws_bedrockagent_knowledge_base.procedures.id
      DS_ID      = aws_bedrockagent_data_source.documents.data_source_id
      AWS_REGION = local.region
    }
    command = <<-EOT
      set -e
      job=$(aws bedrock-agent start-ingestion-job --knowledge-base-id "$KB_ID" --data-source-id "$DS_ID" --region "$AWS_REGION" --query ingestionJob.ingestionJobId --output text)
      for i in $(seq 1 120); do
        status=$(aws bedrock-agent get-ingestion-job --knowledge-base-id "$KB_ID" --data-source-id "$DS_ID" --ingestion-job-id "$job" --region "$AWS_REGION" --query ingestionJob.status --output text)
        case "$status" in
          COMPLETE) aws bedrock-agent get-ingestion-job --knowledge-base-id "$KB_ID" --data-source-id "$DS_ID" --ingestion-job-id "$job" --region "$AWS_REGION" --query 'ingestionJob.statistics' --output json; exit 0 ;;
          FAILED|STOPPED) echo "knowledge base ingestion $status" >&2; aws bedrock-agent get-ingestion-job --knowledge-base-id "$KB_ID" --data-source-id "$DS_ID" --ingestion-job-id "$job" --region "$AWS_REGION" --query 'ingestionJob.failureReasons' --output text >&2; exit 1 ;;
        esac
        sleep 5
      done
      echo "knowledge base ingestion didn't finish in 10 minutes" >&2
      exit 1
    EOT
  }

  depends_on = [aws_s3_object.document, aws_s3_object.document_metadata]
}
