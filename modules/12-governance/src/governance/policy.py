"""Build the CloudWatch Logs data protection policy every CareConnect log group uses.

The policy has two statements over the same managed data identifiers:
- Audit: report findings (to module 12's findings log group when one is given)
- Deidentify: mask matches in stored log events

This is the second line of defense. The first is the logs helper's
allowlist, which keeps patient fields out of log records to begin with.

Terraform builds the same document in infra/logs.tf from the same JSON file;
tests/test_policy.py checks the two agree.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

IDENTIFIERS_FILE = Path(__file__).resolve().parents[2] / "policy" / "data-protection-identifiers.json"
ARN_PREFIX = "arn:aws:dataprotection::aws:data-identifier/"


def identifier_arns(path: Path = IDENTIFIERS_FILE) -> list[str]:
    return [ARN_PREFIX + i for i in json.loads(path.read_text(encoding="utf-8"))["identifiers"]]


def document(name: str, findings_log_group: Optional[str] = None, path: Path = IDENTIFIERS_FILE) -> dict:
    arns = identifier_arns(path)
    destination = {"CloudWatchLogs": {"LogGroup": findings_log_group}} if findings_log_group else {}
    return {
        "Name": name,
        "Description": "CareConnect: mask patient identifiers in logs (demo, synthetic data)",
        "Version": "2021-06-01",
        "Statement": [
            {"Sid": "audit", "DataIdentifier": arns, "Operation": {"Audit": {"FindingsDestination": destination}}},
            {"Sid": "redact", "DataIdentifier": arns, "Operation": {"Deidentify": {"MaskConfig": {}}}},
        ],
    }


if __name__ == "__main__":
    print(json.dumps(document("careconnect-example"), indent=2))
