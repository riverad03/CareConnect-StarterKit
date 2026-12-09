"""Rules in scripts/release/governance_scan.py (module 12, Requirement 4.5)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "release"))
import governance_scan as gs  # noqa: E402

TAGS = {"project": "careconnect", "careconnect:module": "08-ehr-data", "careconnect:deployment": "demo"}
CMK, AWSKEY = "arn:aws:kms:us-west-2:111111111111:key/cmk", "arn:aws:kms:us-west-2:111111111111:key/aws"  # careconnect:allow-hardcoded test fixture ARNs
MANAGERS = {CMK: "CUSTOMER", AWSKEY: "AWS"}


def res(kind, facts, tags=None, name="r"):
    return gs.Resource(kind, name, f"arn:{kind}", dict(TAGS if tags is None else tags), facts)


def rules_for(resource):
    return [f.rule for f in gs.evaluate([resource], MANAGERS)]


@pytest.mark.parametrize("arn, expected", [
    ("arn:aws:dynamodb:us-west-2:1:table/careconnect-demo-08-ehr", ("dynamodb", "careconnect-demo-08-ehr")),
    ("arn:aws:lambda:us-west-2:1:function:careconnect-demo-08-ehr-read", ("lambda", "careconnect-demo-08-ehr-read")),
    ("arn:aws:logs:us-west-2:1:log-group:/aws/lambda/careconnect-demo-08-ehr-read", ("logs", "/aws/lambda/careconnect-demo-08-ehr-read")),
    ("arn:aws:logs:us-west-2:1:log-group:/x:*", ("logs", "/x")),
    ("arn:aws:secretsmanager:us-west-2:1:secret:careconnect/demo/genesys-oauth-AbCdEf", ("secret", "careconnect/demo/genesys-oauth-AbCdEf")),
    ("arn:aws:s3:::careconnect-demo-12-trail", ("s3", "careconnect-demo-12-trail")),
    ("arn:aws:kms:us-west-2:1:key/abc", ("kms", "abc")),
    ("arn:aws:ssm:us-west-2:1:parameter/careconnect/demo/x", ("ssm", "/careconnect/demo/x")),
])
def test_classify(arn, expected):
    assert gs.classify(arn) == expected


def test_tags_required():
    assert rules_for(res("ssm", {}, tags={"project": "careconnect"})) == ["TAGS"]
    assert rules_for(res("ssm", {})) == []


@pytest.mark.parametrize("kind, good, bad, rule", [
    ("dynamodb", {"sse_type": "KMS", "kms_key": CMK}, {"sse_type": "KMS", "kms_key": AWSKEY}, "DDB_CMK"),
    ("s3", {"sse_algorithm": "aws:kms", "kms_key": CMK}, {"sse_algorithm": "AES256"}, "S3_CMK"),
    ("lambda", {"kms_key": CMK}, {"kms_key": None}, "LAMBDA_ENV_CMK"),
    ("secret", {"kms_key": CMK}, {}, "SECRET_CMK"),
    ("kms", {"manager": "CUSTOMER", "state": "Enabled", "rotation": True}, {"manager": "CUSTOMER", "state": "Enabled", "rotation": False}, "KMS_ROTATION"),
])
def test_encryption_rules(kind, good, bad, rule):
    assert rules_for(res(kind, good)) == []
    assert rules_for(res(kind, bad)) == [rule]


def test_kms_pending_deletion_and_aws_keys_skipped():
    assert rules_for(res("kms", {"manager": "CUSTOMER", "state": "PendingDeletion"})) == []
    assert rules_for(res("kms", {"manager": "AWS", "state": "Enabled", "rotation": False})) == []


def test_log_group_rules():
    assert rules_for(res("logs", {"kms_key": CMK, "retention_days": 7, "data_protection": True})) == []
    assert rules_for(res("logs", {})) == ["LOGS_CMK", "LOGS_RETENTION", "LOGS_DATA_PROTECTION"]
    findings_group = res("logs", {"kms_key": CMK, "retention_days": 30, "data_protection": False}, tags={**TAGS, "careconnect:role": "findings"})
    assert rules_for(findings_group) == []


@pytest.mark.parametrize("document, bad", [
    ({"Statement": [{"Effect": "Allow", "Action": ["dynamodb:GetItem"], "Resource": "x"}]}, False),
    ({"Statement": [{"Effect": "Allow", "Action": "dynamodb:*", "Resource": "x"}]}, True),
    ({"Statement": {"Effect": "Allow", "Action": ["s3:Get*"], "Resource": "x"}}, True),
    ({"Statement": [{"Effect": "Allow", "NotAction": ["iam:*"], "Resource": "*"}]}, True),
    ({"Statement": [{"Effect": "Deny", "Action": "*", "Resource": "*"}]}, False),
    ({"Statement": [{"Effect": "Allow", "Action": ["xray:PutTraceSegments"], "Resource": "*"}]}, False),  # wildcard resource is fine
])
def test_iam_wildcards(document, bad):
    role = res("iam_role", {"policies": {"p": document}})
    assert (rules_for(role) == ["IAM_NO_WILDCARD"]) is bad


GUARDRAIL = "example-guardrail-arn:1"  # the rule checks the condition key, not the value


@pytest.mark.parametrize("statement, bad", [
    ({"Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"], "Resource": "x",
      "Condition": {"StringEquals": {"bedrock:GuardrailIdentifier": GUARDRAIL}}}, False),
    ({"Effect": "Allow", "Action": "bedrock:InvokeModel", "Resource": "x"}, True),
    ({"Effect": "Allow", "Action": ["bedrock:InvokeModelWithResponseStream"], "Resource": "x",
      "Condition": {"StringEquals": {"aws:RequestedRegion": "us-west-2"}}}, True),
    ({"Effect": "Allow", "Action": ["bedrock:ApplyGuardrail"], "Resource": "x"}, False),
    ({"Effect": "Deny", "Action": ["bedrock:InvokeModel"], "Resource": "*"}, False),
    # Knowledge base embeddings: the only exception, and only in its exact form.
    ({"Sid": "KnowledgeBaseEmbeddings", "Effect": "Allow", "Action": "bedrock:InvokeModel",
      "Resource": "arn:aws:bedrock:us-west-2::foundation-model/amazon.titan-embed-text-v2:0"}, False),
    ({"Sid": "KnowledgeBaseEmbeddings", "Effect": "Allow", "Action": "bedrock:InvokeModel",
      "Resource": "arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0"}, True),
    ({"Sid": "Embeddings", "Effect": "Allow", "Action": "bedrock:InvokeModel",
      "Resource": "arn:aws:bedrock:us-west-2::foundation-model/amazon.titan-embed-text-v2:0"}, True),
    ({"Sid": "KnowledgeBaseEmbeddings", "Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      "Resource": "arn:aws:bedrock:us-west-2::foundation-model/amazon.titan-embed-text-v2:0"}, True),
])
def test_bedrock_requires_guardrail_condition(statement, bad):  # 12-governance requirement 9.2
    role = res("iam_role", {"policies": {"p": {"Statement": [statement]}}})
    assert ("BEDROCK_GUARDRAIL_REQUIRED" in rules_for(role)) is bad


def test_trail_rule():
    assert gs.rule_trail([{"name": "t", "logging": True, "multi_region": True, "management_events": True}]) == []
    assert [f.rule for f in gs.rule_trail([{"name": "t", "logging": False, "multi_region": True, "management_events": True}])] == ["TRAIL"]
    assert [f.rule for f in gs.rule_trail([])] == ["TRAIL"]


def report(group, *identifiers):
    return json.dumps({
        "resourceArn": f"arn:aws:logs:us-west-2:1:log-group:{group}:*",
        "dataIdentifiers": [{"name": n, "count": c, "detections": [{"start": 1, "end": 5}]} for n, c in identifiers],
    })


def test_findings_skip_delivery_checks_and_canary():
    messages = [
        "Permissions are set correctly to allow AWS CloudWatch Logs to write into your logs while creating a subscription.",
        report("/careconnect/demo/12-governance/canary", ("Ssn-US", 1)),
    ]
    assert gs.summarize_findings(messages) == {}
    assert gs.rule_findings({}, 60) == [] and gs.rule_findings(None, 60) == []


def test_findings_name_source_and_identifier_counts():
    messages = [
        report("/aws/lambda/careconnect-demo-08-ehr-read", ("Name", 1), ("DateOfBirth", 1)),
        report("/aws/lambda/careconnect-demo-08-ehr-read", ("Name", 2)),
    ]
    summary = gs.summarize_findings(messages)
    assert summary == {"/aws/lambda/careconnect-demo-08-ehr-read": {"Name": 3, "DateOfBirth": 1}}
    finding = gs.rule_findings(summary, 60)[0]
    assert finding.rule == "DP_FINDINGS" and finding.resource.endswith("08-ehr-read")
    assert "DateOfBirth x1" in finding.reason and "Name x3" in finding.reason
