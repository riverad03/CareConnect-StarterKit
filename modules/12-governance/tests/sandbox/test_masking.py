"""Sandbox test: CloudWatch Logs masks patient identifiers and reports a finding (Requirement 2.5).

Opt-in:
    CARECONNECT_SANDBOX=1 AWS_REGION=us-west-2 pytest tests/sandbox -m sandbox -s

Writes one synthetic event to module 12's canary log group, reads it back
(reads return masked data unless the caller has logs:Unmask), and waits for
a findings report. Every value written here is synthetic.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import boto3
import pytest

pytestmark = [
    pytest.mark.sandbox,
    pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 to run against a sandbox"),
]

INFRA = Path(__file__).resolve().parents[2] / "infra"
# Synthetic only. 078-05-1120 is a well-known invalid sample SSN.
SSN = "078-05-1120"
EVENT = f"synthetic masking test: patient Jane Testcase, social security number {SSN}, date of birth 1970-05-06"


@pytest.fixture(scope="module")
def outputs():
    raw = subprocess.run(["terraform", f"-chdir={INFRA}", "output", "-json"], capture_output=True, text=True, check=True).stdout
    return {k: v["value"] for k, v in json.loads(raw).items()}


def test_identifiers_masked_and_reported(outputs):
    logs = boto3.client("logs")
    canary, findings = outputs["canary_log_group"], outputs["findings_log_group"]
    stream = f"masking-test-{int(time.time())}"
    logs.create_log_stream(logGroupName=canary, logStreamName=stream)
    started = int(time.time() * 1000)
    logs.put_log_events(logGroupName=canary, logStreamName=stream, logEvents=[{"timestamp": started, "message": EVENT}])

    stored = None
    for _ in range(30):
        events = logs.get_log_events(logGroupName=canary, logStreamName=stream, startFromHead=True)["events"]
        if events:
            stored = events[0]["message"]
            break
        time.sleep(2)
    assert stored is not None, "event never appeared"
    assert SSN not in stored, "SSN was not masked"
    assert "*" in stored
    print(f"stored event is masked ({len(stored)} chars)")

    reported = 0
    for _ in range(40):  # findings reports can take a few minutes
        reported = len(logs.filter_log_events(logGroupName=findings, startTime=started - 60_000)["events"])
        if reported:
            break
        time.sleep(10)
    assert reported, "no findings report arrived within about 7 minutes"
    print(f"{reported} findings report(s) delivered to {findings}")
