#!/usr/bin/env python3
"""Governance scan: prove deployed CareConnect resources meet the baseline (module 12, Requirement 4).

Release tier, read-only. Finds resources tagged project=careconnect and
careconnect:deployment=<name> (plus IAM roles by name prefix, which the
Tagging API doesn't cover) and checks:

    TAGS                  project, careconnect:module, careconnect:deployment present
    DDB_CMK               DynamoDB tables use a customer-managed KMS key
    S3_CMK                S3 buckets default to SSE-KMS with a customer-managed key
    KMS_ROTATION          enabled customer-managed keys rotate
    LAMBDA_ENV_CMK        Lambda environments are encrypted with a customer-managed key
    LOGS_CMK              log groups use a KMS key
    LOGS_RETENTION        log groups have a retention period
    LOGS_DATA_PROTECTION  log groups have a data protection policy (not the findings group)
    SECRET_CMK            secrets use a customer-managed key
    IAM_NO_WILDCARD       no "*" (or NotAction) in Allow statements of CareConnect roles' policies
    BEDROCK_GUARDRAIL_REQUIRED  roles that may invoke Bedrock models must require module 12's
                          guardrail (condition key bedrock:GuardrailIdentifier)
    TRAIL                 a logging, multi-Region trail records management events
    DP_FINDINGS           no data protection findings in the time window

Usage:
    uv run scripts/release/governance_scan.py --deployment demo [--module 08-ehr-data] [--since 60] [--region us-west-2]

Prints "<resource> <rule>: <reason>" per failure and exits 1 on any failure.
Never prints secret values or log contents.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import unquote

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _common import EXIT_FINDINGS, EXIT_OK  # noqa: E402

REQUIRED_TAGS = ("project", "careconnect:module", "careconnect:deployment")


@dataclass
class Finding:
    resource: str
    rule: str
    reason: str

    def __str__(self) -> str:
        return f"{self.resource} {self.rule}: {self.reason}"


@dataclass
class Resource:
    kind: str                      # dynamodb, s3, kms, lambda, logs, secret, iam_role, ssm, other
    name: str
    arn: str
    tags: dict[str, str]
    facts: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- classification

def classify(arn: str) -> tuple[str, str]:
    """Map an ARN to (kind, short name)."""
    parts = arn.split(":", 5)
    service, rest = parts[2], parts[5] if len(parts) > 5 else ""
    if service == "dynamodb" and rest.startswith("table/"):
        return "dynamodb", rest.split("/", 1)[1]
    if service == "s3":
        return "s3", rest
    if service == "kms" and rest.startswith("key/"):
        return "kms", rest.split("/", 1)[1]
    if service == "lambda" and rest.startswith("function:"):
        return "lambda", rest.split(":")[1]
    if service == "logs" and rest.startswith("log-group:"):
        return "logs", rest.split(":", 1)[1].removesuffix(":*")
    if service == "secretsmanager" and rest.startswith("secret:"):
        return "secret", rest.split(":", 1)[1]
    if service == "ssm" and rest.startswith("parameter"):
        return "ssm", unquote(rest[len("parameter"):])
    if service == "iam" and rest.startswith("role/"):
        return "iam_role", rest.split("/")[-1]
    return "other", rest


# --------------------------------------------------------------------------- rules (pure)

def rule_tags(r: Resource) -> list[Finding]:
    missing = [t for t in REQUIRED_TAGS if not r.tags.get(t)]
    return [Finding(r.name, "TAGS", f"missing tags: {', '.join(missing)}")] if missing else []


def _cmk(key: Optional[str], managers: dict[str, str]) -> bool:
    return bool(key) and managers.get(key) == "CUSTOMER"


def rule_dynamodb(r: Resource, managers: dict[str, str]) -> list[Finding]:
    if r.facts.get("sse_type") != "KMS" or not _cmk(r.facts.get("kms_key"), managers):
        return [Finding(r.name, "DDB_CMK", "table isn't encrypted with a customer-managed KMS key")]
    return []


def rule_s3(r: Resource, managers: dict[str, str]) -> list[Finding]:
    if r.facts.get("sse_algorithm") not in ("aws:kms", "aws:kms:dsse") or not _cmk(r.facts.get("kms_key"), managers):
        return [Finding(r.name, "S3_CMK", "default encryption isn't SSE-KMS with a customer-managed key")]
    return []


def rule_kms(r: Resource) -> list[Finding]:
    if r.facts.get("manager") != "CUSTOMER" or r.facts.get("state") != "Enabled":
        return []
    return [] if r.facts.get("rotation") else [Finding(r.name, "KMS_ROTATION", "automatic rotation is off")]


def rule_lambda(r: Resource, managers: dict[str, str]) -> list[Finding]:
    if not _cmk(r.facts.get("kms_key"), managers):
        return [Finding(r.name, "LAMBDA_ENV_CMK", "environment isn't encrypted with a customer-managed key")]
    return []


def rule_logs(r: Resource) -> list[Finding]:
    found = []
    if not r.facts.get("kms_key"):
        found.append(Finding(r.name, "LOGS_CMK", "log group has no KMS key"))
    if not r.facts.get("retention_days"):
        found.append(Finding(r.name, "LOGS_RETENTION", "log group keeps logs forever"))
    if r.tags.get("careconnect:role") != "findings" and not r.facts.get("data_protection"):
        found.append(Finding(r.name, "LOGS_DATA_PROTECTION", "no data protection policy"))
    return found


def rule_secret(r: Resource, managers: dict[str, str]) -> list[Finding]:
    if not _cmk(r.facts.get("kms_key"), managers):
        return [Finding(r.name, "SECRET_CMK", "secret uses the AWS managed key")]
    return []


def wildcard_statements(document: dict) -> list[str]:
    """Sids (or indexes) of Allow statements with '*' in an action, or using NotAction."""
    statements = document.get("Statement", [])
    if isinstance(statements, dict):
        statements = [statements]
    bad = []
    for index, s in enumerate(statements):
        if s.get("Effect") != "Allow":
            continue
        actions = s.get("Action", [])
        actions = [actions] if isinstance(actions, str) else actions
        if "NotAction" in s or any("*" in a for a in actions):
            bad.append(s.get("Sid") or f"statement {index}")
    return bad


BEDROCK_INVOKE = re.compile(r"^bedrock:(\*|InvokeModel.*)$", re.I)


EMBEDDING_MODEL_ARN = re.compile(r"^arn:[a-z-]+:bedrock:[a-z0-9-]+::foundation-model/[a-z0-9.-]*embed[a-z0-9.:-]*$", re.I)


def is_embedding_only(statement: dict) -> bool:
    """The one exception (modules/README.md section 10): a knowledge base service role's
    statement with Sid KnowledgeBaseEmbeddings, granting only bedrock:InvokeModel on
    embedding foundation models. Guardrails don't apply to embedding models, which
    return vectors, not text."""
    actions = statement.get("Action", [])
    actions = [actions] if isinstance(actions, str) else actions
    resources = statement.get("Resource", [])
    resources = [resources] if isinstance(resources, str) else resources
    return (statement.get("Sid") == "KnowledgeBaseEmbeddings" and [a.lower() for a in actions] == ["bedrock:invokemodel"]
            and bool(resources) and all(EMBEDDING_MODEL_ARN.match(r) for r in resources))


def bedrock_without_guardrail(document: dict) -> list[str]:
    """Sids (or indexes) of Allow statements that permit Bedrock model invocation without requiring a guardrail.

    The module contract (modules/README.md section 10) requires the condition
    key bedrock:GuardrailIdentifier on every statement that allows
    bedrock:InvokeModel or bedrock:InvokeModelWithResponseStream (Converse uses
    these permissions), so AWS refuses calls that skip module 12's guardrail.
    """
    statements = document.get("Statement", [])
    statements = [statements] if isinstance(statements, dict) else statements
    found = []
    for i, statement in enumerate(statements):
        if statement.get("Effect") != "Allow":
            continue
        actions = statement.get("Action", [])
        actions = [actions] if isinstance(actions, str) else actions
        if not any(BEDROCK_INVOKE.match(a) for a in actions):
            continue
        if is_embedding_only(statement):
            continue
        keys = {k.lower() for block in (statement.get("Condition") or {}).values() for k in block}
        if "bedrock:guardrailidentifier" not in keys:
            found.append(statement.get("Sid") or f"statement {i}")
    return found


def rule_iam(r: Resource) -> list[Finding]:
    found = []
    for policy_name, document in r.facts.get("policies", {}).items():
        for sid in wildcard_statements(document):
            found.append(Finding(r.name, "IAM_NO_WILDCARD", f"{policy_name}: {sid} allows a wildcard action"))
        for sid in bedrock_without_guardrail(document):
            found.append(Finding(r.name, "BEDROCK_GUARDRAIL_REQUIRED",
                                 f"{policy_name}: {sid} allows model invocation without the bedrock:GuardrailIdentifier condition"))
    return found


def rule_trail(trails: list[dict]) -> list[Finding]:
    good = [t for t in trails if t.get("logging") and t.get("multi_region") and t.get("management_events")]
    if good:
        return []
    return [Finding("account", "TRAIL", "no logging, multi-Region CloudTrail trail with management events")]


def summarize_findings(messages: list[str]) -> dict[str, dict[str, int]]:
    """Group findings reports by source log group: {log group: {identifier: count}}.

    Skips CloudWatch's delivery-check messages (not JSON) and reports from the
    canary log group, which module 12's masking test writes to on purpose.
    Reports carry identifier names, counts and offsets, never the data itself.
    """
    summary: dict[str, dict[str, int]] = {}
    for message in messages:
        try:
            report = json.loads(message)
        except ValueError:
            continue
        source = report.get("resourceArn", "").split(":log-group:", 1)[-1].removesuffix(":*")
        if not source or source.endswith("/12-governance/canary"):
            continue
        counts = summary.setdefault(source, {})
        for identifier in report.get("dataIdentifiers", []):
            counts[identifier.get("name", "?")] = counts.get(identifier.get("name", "?"), 0) + int(identifier.get("count", 0))
    return summary


def rule_findings(summary: Optional[dict[str, dict[str, int]]], minutes: int) -> list[Finding]:
    return [
        Finding(source, "DP_FINDINGS", f"masked in the last {minutes} minutes: " + ", ".join(f"{k} x{v}" for k, v in sorted(ids.items())))
        for source, ids in sorted((summary or {}).items())
    ]


def evaluate(resources: list[Resource], managers: dict[str, str]) -> list[Finding]:
    rules: dict[str, Callable[[Resource], list[Finding]]] = {
        "dynamodb": lambda r: rule_dynamodb(r, managers),
        "s3": lambda r: rule_s3(r, managers),
        "kms": rule_kms,
        "lambda": lambda r: rule_lambda(r, managers),
        "logs": rule_logs,
        "secret": lambda r: rule_secret(r, managers),
        "iam_role": rule_iam,
    }
    findings: list[Finding] = []
    for r in resources:
        findings += rule_tags(r)
        if r.kind in rules:
            findings += rules[r.kind](r)
    return findings


# --------------------------------------------------------------------------- gathering (AWS, read-only)

class Gatherer:
    def __init__(self, session: Any):
        self.session = session
        self.region = session.region_name
        self._managers: dict[str, str] = {}

    def client(self, name: str, region: Optional[str] = None):
        return self.session.client(name, region_name=region or self.region)

    def key_manager(self, key: Optional[str]) -> Optional[str]:
        if not key:
            return None
        if key not in self._managers:
            meta = self.client("kms").describe_key(KeyId=key)["KeyMetadata"]
            self._managers[key] = meta["KeyManager"]
        return self._managers[key]

    def discover(self, deployment: str, module: Optional[str]) -> list[Resource]:
        filters = [{"Key": "project", "Values": ["careconnect"]}, {"Key": "careconnect:deployment", "Values": [deployment]}]
        if module:
            filters.append({"Key": "careconnect:module", "Values": [module]})
        found = []
        for page in self.client("resourcegroupstaggingapi").get_paginator("get_resources").paginate(TagFilters=filters):
            for item in page["ResourceTagMappingList"]:
                kind, name = classify(item["ResourceARN"])
                tags = {t["Key"]: t["Value"] for t in item.get("Tags", [])}
                found.append(Resource(kind, name, item["ResourceARN"], tags))
        found += self._iam_roles(deployment, module)
        return found

    def _iam_roles(self, deployment: str, module: Optional[str]) -> list[Resource]:
        iam = self.client("iam")
        prefix = f"careconnect-{deployment}-" + (module.split("-", 1)[0] + "-" if module else "")
        roles = []
        for page in iam.get_paginator("list_roles").paginate():
            for role in page["Roles"]:
                if role["RoleName"].startswith(prefix):
                    tags = {t["Key"]: t["Value"] for t in iam.list_role_tags(RoleName=role["RoleName"]).get("Tags", [])}
                    roles.append(Resource("iam_role", role["RoleName"], role["Arn"], tags))
        return roles

    def fill(self, r: Resource) -> None:
        if r.kind == "dynamodb":
            sse = self.client("dynamodb").describe_table(TableName=r.name)["Table"].get("SSEDescription", {})
            r.facts = {"sse_type": sse.get("SSEType"), "kms_key": sse.get("KMSMasterKeyArn")}
        elif r.kind == "s3":
            try:
                rules = self.client("s3").get_bucket_encryption(Bucket=r.name)["ServerSideEncryptionConfiguration"]["Rules"]
                default = rules[0]["ApplyServerSideEncryptionByDefault"]
                r.facts = {"sse_algorithm": default.get("SSEAlgorithm"), "kms_key": default.get("KMSMasterKeyID")}
            except Exception:  # noqa: BLE001 - no configuration means the default (not a CMK)
                r.facts = {}
        elif r.kind == "kms":
            kms = self.client("kms")
            meta = kms.describe_key(KeyId=r.arn)["KeyMetadata"]
            r.facts = {"manager": meta["KeyManager"], "state": meta["KeyState"]}
            if meta["KeyManager"] == "CUSTOMER" and meta["KeyState"] == "Enabled":
                r.facts["rotation"] = kms.get_key_rotation_status(KeyId=r.arn)["KeyRotationEnabled"]
        elif r.kind == "lambda":
            r.facts = {"kms_key": self.client("lambda").get_function_configuration(FunctionName=r.name).get("KMSKeyArn")}
        elif r.kind == "logs":
            logs = self.client("logs")
            group = next((g for g in logs.describe_log_groups(logGroupNamePrefix=r.name)["logGroups"] if g["logGroupName"] == r.name), {})
            try:
                policy = logs.get_data_protection_policy(logGroupIdentifier=r.name).get("policyDocument")
            except Exception:  # noqa: BLE001
                policy = None
            r.facts = {"kms_key": group.get("kmsKeyId"), "retention_days": group.get("retentionInDays"), "data_protection": bool(policy)}
        elif r.kind == "secret":
            r.facts = {"kms_key": self.client("secretsmanager").describe_secret(SecretId=r.arn).get("KmsKeyId")}
        elif r.kind == "iam_role":
            iam = self.client("iam")
            policies = {}
            for name in iam.list_role_policies(RoleName=r.name)["PolicyNames"]:
                policies[name] = iam.get_role_policy(RoleName=r.name, PolicyName=name)["PolicyDocument"]
            for attached in iam.list_attached_role_policies(RoleName=r.name)["AttachedPolicies"]:
                if ":iam::aws:policy/" in attached["PolicyArn"]:
                    continue  # AWS managed policies are AWS's to scope
                version = iam.get_policy(PolicyArn=attached["PolicyArn"])["Policy"]["DefaultVersionId"]
                policies[attached["PolicyName"]] = iam.get_policy_version(PolicyArn=attached["PolicyArn"], VersionId=version)["PolicyVersion"]["Document"]
            r.facts = {"policies": policies}

    def trails(self) -> list[dict]:
        result = []
        for trail in self.client("cloudtrail").describe_trails(includeShadowTrails=True)["trailList"]:
            home = self.client("cloudtrail", trail["HomeRegion"])
            status = home.get_trail_status(Name=trail["TrailARN"])
            selectors = home.get_event_selectors(TrailName=trail["TrailARN"])
            management = any(s.get("IncludeManagementEvents") for s in selectors.get("EventSelectors") or []) or any(
                any(f.get("Field") == "eventCategory" and "Management" in f.get("Equals", []) for f in s.get("FieldSelectors", []))
                for s in selectors.get("AdvancedEventSelectors") or []
            )
            result.append({"name": trail["Name"], "logging": status.get("IsLogging"), "multi_region": trail.get("IsMultiRegionTrail"), "management_events": management})
        return result

    def findings(self, deployment: str, minutes: int) -> Optional[dict[str, dict[str, int]]]:
        """None when module 12 isn't deployed; otherwise a summary by source log group."""
        group = f"/careconnect/{deployment}/12-governance/data-protection-findings"
        logs = self.client("logs")
        if not logs.describe_log_groups(logGroupNamePrefix=group)["logGroups"]:
            return None
        start = int((time.time() - minutes * 60) * 1000)
        messages = []
        for page in logs.get_paginator("filter_log_events").paginate(logGroupName=group, startTime=start):
            messages += [e["message"] for e in page["events"]]
        return summarize_findings(messages)


def scan(session: Any, deployment: str, module: Optional[str], minutes: int) -> tuple[list[Finding], int, list[dict], Optional[dict]]:
    gatherer = Gatherer(session)
    resources = gatherer.discover(deployment, module)
    for r in resources:
        gatherer.fill(r)
    keys = {r.facts.get("kms_key") for r in resources if r.facts.get("kms_key")}
    managers = {k: gatherer.key_manager(k) for k in keys}
    findings = evaluate(resources, managers)
    trails = gatherer.trails()
    findings += rule_trail(trails)
    summary = gatherer.findings(deployment, minutes)
    findings += rule_findings(summary, minutes)
    return findings, len(resources), trails, summary


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--module")
    parser.add_argument("--since", type=int, default=60, help="minutes of data protection findings to check")
    parser.add_argument("--region")
    args = parser.parse_args(argv)

    session = boto3.session.Session(region_name=args.region) if args.region else boto3.session.Session()
    findings, checked, trails, summary = scan(session, args.deployment, args.module, args.since)
    scope = f"{args.deployment}/{args.module}" if args.module else args.deployment
    covering = [t["name"] for t in trails if t.get("logging") and t.get("multi_region") and t.get("management_events")]
    dp = "module 12 not deployed" if summary is None else f"{len(summary)} log group(s) with masked data"
    print(f"Checked {checked} resources for {scope}. Trail coverage: {', '.join(covering) or 'none'}. "
          f"Data protection findings: {dp}.")
    if findings:
        print("Governance baseline failures:")
        for f in findings:
            print(f"  {f}")
        return EXIT_FINDINGS
    print("Governance pass: every resource meets the baseline")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
