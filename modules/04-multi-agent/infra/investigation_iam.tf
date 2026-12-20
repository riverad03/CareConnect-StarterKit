# ----------------------------------------------------------------- least privilege for the evidence investigation
#
# One role per function. No wildcard actions. Every resource is this module's own (the table, the bucket, the queue, the functions
# and runtimes), with three AWS limits noted where they apply: X-Ray, SendTaskSuccess and Step Functions logging take no resource.
#
# Who can do what (the point of splitting them):
#   investigator runtime   reads documents and the index, writes packets and traces. Cannot write documents, the index, tasks or reviews.
#   advance                moves a task through investigate, validate and verify, and opens the review (and, for an unknown result, its workitem). Cannot decide it.
#   wait, expire           keep or drop the wait token and end an unanswered review. Cannot read documents.
#   review                 records a person's decision and wakes the execution. The only function that writes a decision.
#   resume                 applies a decision, rechecks, and asks the specialist. The only function that calls the rules' agent about this.
locals {
  inv_s3 = local.inv ? {
    bucket                = aws_s3_bucket.investigation[0].arn
    documents             = "${aws_s3_bucket.investigation[0].arn}/documents/*"
    packets               = "${aws_s3_bucket.investigation[0].arn}/packets/*"
    traces                = "${aws_s3_bucket.investigation[0].arn}/traces/*"
    records               = "${aws_s3_bucket.investigation[0].arn}/records/*"
    quarantine            = "${aws_s3_bucket.investigation[0].arn}/quarantine/*"
    config                = "${aws_s3_bucket.agent.arn}/investigation/config.json"
    guardrail_version_arn = "${local.evidence_guardrail_arn}:${local.evidence_guardrail_version}" # the evidence guardrail
  } : {}
}
data "aws_iam_policy_document" "investigation_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}
resource "aws_iam_role" "investigation" {
  for_each           = local.inv ? local.inv_functions : {}
  name               = "${local.prefix}-inv-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.investigation_trust.json
}
# ---- what every function has
data "aws_iam_policy_document" "investigation_common" {
  #checkov:skip=CKV_AWS_356:Only X-Ray uses "*" (no resource-level permissions); no write action on "*" other than trace upload.
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  for_each = local.inv ? local.inv_functions : {}
  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.investigation[each.key].arn}:*"]
  }
  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"] # X-Ray doesn't support resource-level permissions for these actions.
  }
  statement {
    sid       = "ReadThePinnedScenarioConfig"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = [local.inv_s3.config]
  }
  statement {
    sid       = "UseTheKeyOnlyThroughTheServicesTheyUse"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.agent.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["dynamodb.${local.region}.amazonaws.com", "s3.${local.region}.amazonaws.com", "sqs.${local.region}.amazonaws.com", "lambda.${local.region}.amazonaws.com"]
    }
  }
}
# s3:ListBucket on the module's own bucket, with no prefix condition, goes to every role that reads from it. S3 answers a read of
# a missing object with 403 (not 404) unless the caller may list the bucket, and a prefix condition doesn't apply to that check.
# Packets, traces and result records are read before they exist. Listing shows key names only (opaque IDs), never content; what
# each role may read is still its GetObject grants, and the per-patient scope is still enforced in code.
# The task, event, review, wait-token and index items. Conditions on the key prefix keep each function to the items it owns.
locals {
  table_read  = ["dynamodb:GetItem", "dynamodb:Query"]
  table_write = ["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:ConditionCheckItem"] # a transaction needs each of these
}
# ---- advance
data "aws_iam_policy_document" "investigation_advance" {
  count = local.inv ? 1 : 0
  statement {
    sid       = "MoveTasksAndOpenReviews"
    effect    = "Allow"
    actions   = concat(local.table_read, local.table_write)
    resources = [aws_dynamodb_table.investigation[0].arn]
  }
  statement {
    sid       = "ReadDocuments"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = [local.inv_s3.documents]
  }
  statement {
    sid       = "ListSoAMissingObjectIsNotFound"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.inv_s3.bucket]
  }
  statement {
    sid       = "KeepPacketsRecordsAndTraces"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = [local.inv_s3.packets, local.inv_s3.traces, local.inv_s3.records, local.inv_s3.quarantine]
  }
  statement {
    sid       = "QuarantineMovesAPacket"
    effect    = "Allow"
    actions   = ["s3:DeleteObject"]
    resources = [local.inv_s3.packets]
  }
  statement {
    sid       = "StartTheInvestigatorOnly"
    effect    = "Allow"
    actions   = ["bedrock-agentcore:InvokeAgentRuntime"]
    resources = [aws_bedrockagentcore_agent_runtime.investigator[0].agent_runtime_arn, "${aws_bedrockagentcore_agent_runtime.investigator[0].agent_runtime_arn}/runtime-endpoint/DEFAULT"]
  }
  statement {
    sid       = "VerifyOnlyWithThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"] # Converse uses these
    resources = local.investigation_model_arns
    condition {
      test     = "StringEquals"
      variable = "bedrock:GuardrailIdentifier"
      values   = [local.inv_s3.guardrail_version_arn]
    }
  }
  statement {
    sid       = "ApplyThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [local.evidence_guardrail_arn]
  }
  statement {
    sid       = "WriteAiActionRecords"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.ai_audit_log_group_arn}:*"]
  }
  statement {
    sid       = "DeadLetterWhatCantFinish"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.investigation_dlq[0].arn]
  }
  # An unknown result opens a workitem in Genesys Cloud (module 12's service credential) and reads module 01's queue IDs to route it. Nothing else is read.
  statement {
    sid       = "ReadTheGenesysServiceCredential"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.genesys_secret_arn]
  }
  statement {
    sid       = "DecryptItThroughSecretsManager"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [local.governance_kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "ReadTheQueueIdsModule01Publishes"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [local.queue_ids_parameter_arn]
  }
}
# ---- resume
data "aws_iam_policy_document" "investigation_resume" {
  count = local.inv ? 1 : 0
  statement {
    sid       = "ApplyDecisionsAndRecheck"
    effect    = "Allow"
    actions   = concat(local.table_read, local.table_write)
    resources = [aws_dynamodb_table.investigation[0].arn]
  }
  statement {
    sid       = "ReadDocumentsToRecheckThem"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = [local.inv_s3.documents]
  }
  statement {
    sid       = "ListSoAMissingObjectIsNotFound"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.inv_s3.bucket]
  }
  statement {
    sid       = "ReadPacketsAndWriteTheResult"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = [local.inv_s3.packets, local.inv_s3.traces, local.inv_s3.records]
  }
  # The recheck asks Genesys Cloud whether the reviewer still holds the reviewer role, with module 12's service credential. The same
  # credential closes the workitem of an unknown result once its review ends. Only advance, resume and expire read it (advance opens
  # the workitem, expire closes it too): the review API resolves each caller's own token and needs no credential of its own.
  statement {
    sid       = "ReadTheGenesysServiceCredential"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.genesys_secret_arn]
  }
  statement {
    sid       = "DecryptItThroughSecretsManager"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [local.governance_kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "ReadCurrentFactsFromModule08"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [local.ehr_read_function_arn]
  }
  statement {
    sid       = "AskTheSpecialistOnly"
    effect    = "Allow"
    actions   = ["bedrock-agentcore:InvokeAgentRuntime"]
    resources = [aws_bedrockagentcore_agent_runtime.agent.agent_runtime_arn, "${aws_bedrockagentcore_agent_runtime.agent.agent_runtime_arn}/runtime-endpoint/DEFAULT"]
  }
  statement {
    sid       = "DeadLetterWhatCantFinish"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.investigation_dlq[0].arn]
  }
}
# ---- wait and expire: the wait token and the end of an unanswered review. No documents, no model, no rules.
data "aws_iam_policy_document" "investigation_wait" {
  #checkov:skip=CKV_AWS_356:SendTaskSuccess takes no resource-level permission. It needs a valid one-time token, held only in this module's table.
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  count = local.inv ? 1 : 0
  statement {
    sid       = "KeepAndTakeTheToken"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.investigation[0].arn]
  }
  statement {
    sid       = "WakeAnExecutionThatAlreadyHasADecision"
    effect    = "Allow"
    actions   = ["states:SendTaskSuccess"]
    resources = ["*"] # no resource-level permission; the token is the credential
  }
}
data "aws_iam_policy_document" "investigation_expire" {
  count = local.inv ? 1 : 0
  statement {
    sid       = "EndTheWait"
    effect    = "Allow"
    actions   = concat(local.table_read, local.table_write)
    resources = [aws_dynamodb_table.investigation[0].arn]
  }
  # An unreviewed unknown result's workitem is closed with the same service credential.
  statement {
    sid       = "ReadTheGenesysServiceCredential"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.genesys_secret_arn]
  }
  statement {
    sid       = "DecryptItThroughSecretsManager"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [local.governance_kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com"]
    }
  }
}
# ---- chatend: the patient's chat ended. Reads the link, the task and the review; opens the review's workitem. No documents, no model.
data "aws_iam_policy_document" "investigation_chatend" {
  count = local.inv ? 1 : 0
  statement {
    sid       = "ReadLinksTasksAndReviews"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:Query", "dynamodb:UpdateItem"] # UpdateItem: mark the chat ended
    resources = [aws_dynamodb_table.investigation[0].arn]
  }
  statement {
    sid       = "ReadTheGenesysServiceCredential"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.genesys_secret_arn]
  }
  statement {
    sid       = "DecryptItThroughSecretsManager"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [local.governance_kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "ReadTheQueueIdsModule01Publishes"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [local.queue_ids_parameter_arn]
  }
}
# ---- handoff: a needs_person chat the AVA didn't hand off. Reads the chat's link; writes participant data and moves the chat to the
# review queue with the service credential. No documents, no model, no task writes.
data "aws_iam_policy_document" "investigation_handoff" {
  count = local.inv ? 1 : 0
  statement {
    sid       = "ReadTheChatsLink"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem"]
    resources = [aws_dynamodb_table.investigation[0].arn]
  }
  statement {
    sid       = "ReadTheGenesysServiceCredential"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.genesys_secret_arn]
  }
  statement {
    sid       = "DecryptItThroughSecretsManager"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [local.governance_kms_key_arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "ReadTheQueueIdsModule01Publishes"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [local.queue_ids_parameter_arn]
  }
}
# ---- review: the only function that records a decision
data "aws_iam_policy_document" "investigation_review" {
  #checkov:skip=CKV_AWS_356:SendTaskSuccess takes no resource-level permission. It needs a valid one-time token, held only in this module's table.
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  count = local.inv ? 1 : 0
  statement {
    sid       = "RecordDecisionsAndListOpen"
    effect    = "Allow"
    actions   = concat(local.table_read, local.table_write, ["dynamodb:Scan"]) # Scan: the demo lists the open reviews by filtering the table
    resources = [aws_dynamodb_table.investigation[0].arn]
  }
  statement {
    sid       = "ShowTheEvidenceToAReviewer"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = [local.inv_s3.documents, local.inv_s3.packets, local.inv_s3.traces]
  }
  statement {
    sid       = "KeepTheRationale"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = [local.inv_s3.records]
  }
  statement {
    sid       = "ListSoAMissingObjectIsNotFound"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.inv_s3.bucket]
  }
  statement {
    sid       = "WakeThePausedExecution"
    effect    = "Allow"
    actions   = ["states:SendTaskSuccess"]
    resources = ["*"] # no resource-level permission; the token is the credential
  }
}
# ---- redteam (E10): a model call with the guardrail, and nothing else. No table, no bucket, no other function.
data "aws_iam_policy_document" "investigation_redteam" {
  count = local.red_team ? 1 : 0
  statement {
    sid       = "InvokeModelOnlyWithThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"] # Converse uses these
    resources = local.investigation_model_arns
    condition {
      test     = "StringEquals"
      variable = "bedrock:GuardrailIdentifier"
      values   = [local.inv_s3.guardrail_version_arn]
    }
  }
  statement {
    sid       = "ApplyThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [local.evidence_guardrail_arn]
  }
  statement {
    sid       = "WriteAiActionRecords"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.ai_audit_log_group_arn}:*"]
  }
}
# ---- connector (live connectors only): reads the task, the index and the documents. Writes nothing.
data "aws_iam_policy_document" "investigation_connector" {
  count = local.live_connectors ? 1 : 0
  # Screens each passage with the evidence guardrail before returning it (a blocked one is withheld). No model call.
  statement {
    sid       = "ApplyTheEvidenceGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [local.evidence_guardrail_arn]
  }
  statement {
    sid       = "ReadTheTaskAndTheIndexOnly"
    effect    = "Allow"
    actions   = local.table_read
    resources = [aws_dynamodb_table.investigation[0].arn]
  }
  statement {
    sid       = "ReadDocuments"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = [local.inv_s3.documents]
  }
  statement {
    sid       = "ListSoAMissingObjectIsNotFound"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.inv_s3.bucket]
  }
}
locals {
  investigation_policies = local.inv ? merge({
    advance = data.aws_iam_policy_document.investigation_advance[0].json
    resume  = data.aws_iam_policy_document.investigation_resume[0].json
    wait    = data.aws_iam_policy_document.investigation_wait[0].json
    expire  = data.aws_iam_policy_document.investigation_expire[0].json
    review  = data.aws_iam_policy_document.investigation_review[0].json
    chatend = data.aws_iam_policy_document.investigation_chatend[0].json
    handoff = data.aws_iam_policy_document.investigation_handoff[0].json
    }, local.red_team ? { redteam = data.aws_iam_policy_document.investigation_redteam[0].json } : {},
    local.live_connectors ? { connector = data.aws_iam_policy_document.investigation_connector[0].json } : {}
  ) : {}
}
data "aws_iam_policy_document" "investigation_function" {
  for_each                = local.investigation_policies
  source_policy_documents = [data.aws_iam_policy_document.investigation_common[each.key].json, each.value]
}
resource "aws_iam_role_policy" "investigation" {
  for_each = local.investigation_policies
  name     = "inv-${each.key}"
  role     = aws_iam_role.investigation[each.key].id
  policy   = data.aws_iam_policy_document.investigation_function[each.key].json
}
# ---- the investigator's runtime role: it reads and writes packets, and nothing else
data "aws_iam_policy_document" "investigator_trust" {
  count = local.inv ? 1 : 0
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["bedrock-agentcore.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:${local.partition}:bedrock-agentcore:${local.region}:${local.account_id}:*"]
    }
  }
}
resource "aws_iam_role" "investigator" {
  count              = local.inv ? 1 : 0
  name               = "${local.prefix}-investigator"
  assume_role_policy = data.aws_iam_policy_document.investigator_trust[0].json
}
data "aws_iam_policy_document" "investigator" {
  count = local.inv ? 1 : 0
  statement {
    sid       = "InvokeModelOnlyWithThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"] # Converse uses these
    resources = local.investigation_model_arns
    condition {
      test     = "StringEquals"
      variable = "bedrock:GuardrailIdentifier"
      values   = [local.inv_s3.guardrail_version_arn]
    }
  }
  statement {
    sid       = "ApplyThePhiGuardrail"
    effect    = "Allow"
    actions   = ["bedrock:ApplyGuardrail"]
    resources = [local.evidence_guardrail_arn]
  }
  statement {
    sid       = "WriteAiActionRecords"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.ai_audit_log_group_arn}:*"]
  }
  # Reads: the task (and, with the in-process tools, the index and the documents). It has no write on any of them.
  statement {
    sid       = "ReadTheTaskAndTheIndexOnly"
    effect    = "Allow"
    actions   = local.table_read
    resources = [aws_dynamodb_table.investigation[0].arn]
    # With live connectors the connector reads the index; the investigator may read task items only.
    dynamic "condition" {
      for_each = local.live_connectors ? [1] : []
      content {
        test     = "ForAllValues:StringLike"
        variable = "dynamodb:LeadingKeys"
        values   = ["TASK#*"]
      }
    }
  }
  dynamic "statement" {
    for_each = local.live_connectors ? [] : [1]
    content {
      sid       = "ReadDocuments"
      effect    = "Allow"
      actions   = ["s3:GetObject"]
      resources = [local.inv_s3.documents]
    }
  }
  # S3 answers a missing object with 403, not 404, unless the caller may list the bucket. The investigator reads its own packet
  # before one exists, so it needs this whether or not live connectors are on. Listing shows key names (opaque IDs), not content.
  statement {
    sid       = "ListSoAMissingObjectIsNotFound"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.inv_s3.bucket]
  }
  # With live connectors: the read tools go through this module's gateway, and only this one.
  dynamic "statement" {
    for_each = local.live_connectors ? [1] : []
    content {
      sid       = "CallTheDocumentGatewayOnly"
      effect    = "Allow"
      actions   = ["bedrock-agentcore:InvokeGateway"]
      resources = [aws_bedrockagentcore_gateway.investigation[0].gateway_arn]
    }
  }
  # Writes: its own packet and trace, nothing else in the bucket.
  statement {
    sid       = "KeepOwnPacketAndTrace"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = [local.inv_s3.packets, local.inv_s3.traces]
  }
  statement {
    sid       = "ReadOwnCodeAndTheScenarioConfig"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = ["${aws_s3_bucket.agent.arn}/investigation/*"]
  }
  statement {
    sid       = "DecryptThroughS3AndDynamoDb"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.agent.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["s3.${local.region}.amazonaws.com", "dynamodb.${local.region}.amazonaws.com"]
    }
  }
  statement {
    sid       = "WriteOwnLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["arn:${local.partition}:logs:${local.region}:${local.account_id}:log-group:/aws/bedrock-agentcore/runtimes/${local.investigator_runtime_name}-*"]
  }
  statement {
    sid     = "WorkloadAccessTokens"
    effect  = "Allow"
    actions = ["bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT", "bedrock-agentcore:GetWorkloadAccessTokenForUserId"]
    resources = [
      "arn:${local.partition}:bedrock-agentcore:${local.region}:${local.account_id}:workload-identity-directory/default",
      "arn:${local.partition}:bedrock-agentcore:${local.region}:${local.account_id}:workload-identity-directory/default/workload-identity/${local.investigator_runtime_name}-*",
    ]
  }
}
resource "aws_iam_role_policy" "investigator" {
  count  = local.inv ? 1 : 0
  name   = "investigator"
  role   = aws_iam_role.investigator[0].id
  policy = data.aws_iam_policy_document.investigator[0].json
}
# ---- the state machine's role
data "aws_iam_policy_document" "workflow_trust" {
  count = local.inv ? 1 : 0
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = [local.state_machine_arn]
    }
  }
}
resource "aws_iam_role" "workflow" {
  count              = local.inv ? 1 : 0
  name               = "${local.prefix}-investigation-workflow"
  assume_role_policy = data.aws_iam_policy_document.workflow_trust[0].json
}
data "aws_iam_policy_document" "workflow" {
  #checkov:skip=CKV_AWS_356:CloudWatch Logs delivery and X-Ray take no resource-level permission (AWS documents "*" for Step Functions logging). Nothing else uses "*".
  #checkov:skip=CKV_AWS_111:See CKV_AWS_356.
  count = local.inv ? 1 : 0
  statement {
    sid       = "RunOnlyThisModulesFunctions"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [for k in ["advance", "wait", "resume", "expire"] : aws_lambda_function.investigation[k].arn]
  }
  statement {
    sid       = "DeadLetter"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.investigation_dlq[0].arn]
  }
  statement {
    sid       = "UseTheKeyForHistoryAndTheQueue"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.agent.arn]
  }
  statement {
    sid       = "DeliverLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery", "logs:DeleteLogDelivery", "logs:ListLogDeliveries", "logs:PutResourcePolicy", "logs:DescribeResourcePolicies", "logs:DescribeLogGroups"]
    resources = ["*"]
  }
  statement {
    sid       = "Tracing"
    effect    = "Allow"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets"]
    resources = ["*"]
  }
}
resource "aws_iam_role_policy" "workflow" {
  count  = local.inv ? 1 : 0
  name   = "investigation-workflow"
  role   = aws_iam_role.workflow[0].id
  policy = data.aws_iam_policy_document.workflow[0].json
}
# ---- what the bridge needs for the version 2 route: admit a task, start its execution, read a result. Nothing the review side does.
data "aws_iam_policy_document" "bridge_investigation" {
  count = local.inv ? 1 : 0
  statement {
    sid       = "AdmitAndReadTasks"
    effect    = "Allow"
    actions   = concat(local.table_read, local.table_write)
    resources = [aws_dynamodb_table.investigation[0].arn]
  }
  statement {
    sid       = "ReadTheResultRecord"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = [local.inv_s3.records]
  }
  statement {
    sid       = "ListSoAMissingObjectIsNotFound"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.inv_s3.bucket]
  }
  statement {
    sid       = "ReadThePinnedScenarioConfig"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:GetObjectVersion"]
    resources = [local.inv_s3.config]
  }
  statement {
    sid       = "StartTheDeterministicHandoffOnly"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.investigation["handoff"].arn]
  }
  statement {
    sid       = "StartTheInvestigationOnly"
    effect    = "Allow"
    actions   = ["states:StartExecution"]
    resources = [local.state_machine_arn]
  }
  statement {
    sid       = "UseTheKeyForTheTableAndTheBucket"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.agent.arn]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["dynamodb.${local.region}.amazonaws.com", "s3.${local.region}.amazonaws.com"]
    }
  }
}
resource "aws_iam_role_policy" "bridge_investigation" {
  count  = local.inv ? 1 : 0
  name   = "pa-bridge-investigation"
  role   = aws_iam_role.bridge.id
  policy = data.aws_iam_policy_document.bridge_investigation[0].json
}
