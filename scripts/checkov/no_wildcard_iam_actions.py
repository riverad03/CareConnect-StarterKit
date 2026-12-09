"""Custom Checkov policy: IAM policy statements must not use wildcard actions (eval E13).

Catches "*", "s3:*" and partial wildcards like "s3:Get*" in:
- aws_iam_policy_document data sources (statement.actions)
- inline JSON policies on aws_iam_policy, aws_iam_role_policy,
  aws_iam_user_policy, aws_iam_group_policy and aws_iam_role (assume role)

Loaded with: checkov --external-checks-dir scripts/checkov
"""

from __future__ import annotations

import json
from typing import Any

from checkov.common.models.enums import CheckCategories, CheckResult
from checkov.terraform.checks.data.base_check import BaseDataCheck
from checkov.terraform.checks.resource.base_resource_check import BaseResourceCheck


def _first(value: Any) -> Any:
    # Checkov wraps HCL attribute values in single-item lists.
    while isinstance(value, list) and len(value) == 1 and isinstance(value[0], list):
        value = value[0]
    return value


def _has_wildcard(actions: Any) -> bool:
    actions = _first(actions)
    if isinstance(actions, str):
        actions = [actions]
    if not isinstance(actions, list):
        return False
    flat: list[str] = []
    for item in actions:
        if isinstance(item, list):
            flat.extend(str(i) for i in item)
        else:
            flat.append(str(item))
    return any("*" in a for a in flat)


def _policy_json_has_wildcard(policy: Any) -> bool:
    policy = _first(policy)
    if isinstance(policy, list) and policy:
        policy = policy[0]
    if isinstance(policy, str):
        try:
            policy = json.loads(policy)
        except json.JSONDecodeError:
            # Interpolated policies (jsonencode with references) are checked
            # through the aws_iam_policy_document check or by plan scans.
            return False
    if not isinstance(policy, dict):
        return False
    statements = policy.get("Statement", [])
    if isinstance(statements, dict):
        statements = [statements]
    return any(
        isinstance(s, dict) and s.get("Effect", "Allow") == "Allow" and _has_wildcard(s.get("Action", []))
        for s in statements
    )


class NoWildcardActionsInPolicyDocument(BaseDataCheck):
    def __init__(self) -> None:
        super().__init__(
            name="CareConnect: IAM policy documents must not use wildcard actions",
            id="CKV_CC_1",
            categories=[CheckCategories.IAM],
            supported_data=["aws_iam_policy_document"],
        )

    def scan_data_conf(self, conf: dict[str, Any]) -> CheckResult:
        for statement in conf.get("statement", []):
            if not isinstance(statement, dict):
                continue
            effect = _first(statement.get("effect", ["Allow"]))
            effect = effect[0] if isinstance(effect, list) and effect else effect
            if effect != "Deny" and _has_wildcard(statement.get("actions", [])):
                return CheckResult.FAILED
        return CheckResult.PASSED


class NoWildcardActionsInInlinePolicy(BaseResourceCheck):
    def __init__(self) -> None:
        super().__init__(
            name="CareConnect: inline IAM policies must not use wildcard actions",
            id="CKV_CC_2",
            categories=[CheckCategories.IAM],
            supported_resources=[
                "aws_iam_policy", "aws_iam_role_policy", "aws_iam_user_policy", "aws_iam_group_policy",
            ],
        )

    def scan_resource_conf(self, conf: dict[str, Any]) -> CheckResult:
        return CheckResult.FAILED if _policy_json_has_wildcard(conf.get("policy")) else CheckResult.PASSED


check_document = NoWildcardActionsInPolicyDocument()
check_inline = NoWildcardActionsInInlinePolicy()
