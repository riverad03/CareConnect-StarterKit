"""Tests for scripts/release/ (Requirement 7), using moto instead of real AWS."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "release"))
import log_scan  # noqa: E402
import teardown_scan  # noqa: E402

from _common import REPO_ROOT  # noqa: E402

REGION = "us-east-1"
DEPLOYMENT = "demo"
PERSONA = json.loads(
    (REPO_ROOT / "journey" / "careconnect-health" / "data" / "fhir" / "5bdb0e53-a849-b8ab-28f3-a9770b52a7da.json").read_text()
)["entry"][0]["resource"]


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    with mock_aws():
        yield boto3.session.Session(region_name=REGION)


# ------------------------------------------------------------------ log scan (7.1)

def put_log(session, group: str, message: str):
    logs = session.client("logs")
    logs.create_log_group(logGroupName=group)
    logs.create_log_stream(logGroupName=group, logStreamName="s1")
    logs.put_log_events(
        logGroupName=group, logStreamName="s1",
        logEvents=[{"timestamp": int(time.time() * 1000), "message": message}],
    )


def run_scan(session):
    patterns = log_scan.compile_patterns(log_scan.tokens_from_pack("careconnect-health"))
    since = int((time.time() - 600) * 1000)
    return log_scan.scan(session.client("logs"), log_scan.log_group_prefixes(DEPLOYMENT, None), patterns, since)


def test_tokens_cover_persona():
    tokens = log_scan.tokens_from_pack("careconnect-health")
    assert PERSONA["birthDate"] in tokens["birth_date"]
    assert "Maya Okafor" in tokens["name"]
    assert PERSONA["address"][0]["postalCode"] in tokens["postal_code"]
    assert tokens["medication"] and tokens["condition"]


def test_tokens_cover_diagnostic_report_text():
    tokens = log_scan.tokens_from_pack("careconnect-labs")
    reports = {r["code"]["text"] for f in (REPO_ROOT / "journey" / "careconnect-labs" / "data" / "fhir").glob("*.json")
               for r in (e["resource"] for e in json.loads(f.read_text())["entry"]) if r["resourceType"] == "DiagnosticReport"}
    assert reports and reports <= tokens["condition"]


def test_clean_logs_pass(aws):
    put_log(aws, f"/aws/lambda/careconnect-{DEPLOYMENT}-01-verify", json.dumps({"event": "patient_verified", "outcome": "matched", "patient_ref": PERSONA["id"]}))
    assert run_scan(aws) == {}


@pytest.mark.parametrize("leak, kind", [
    ("verifying Maya Okafor", "name"),
    ("dob=" + PERSONA["birthDate"], "birth_date"),
    ("phone " + PERSONA["telecom"][0]["value"], "phone"),
])
def test_leaks_are_found_by_type_only(aws, capsys, leak, kind):
    put_log(aws, f"/aws/lambda/careconnect-{DEPLOYMENT}-01-verify", leak)
    findings = run_scan(aws)
    assert any(k[2] == kind for k in findings), findings


def test_cli_never_prints_values(aws, capsys):
    put_log(aws, f"/aws/lambda/careconnect-{DEPLOYMENT}-01-verify", "dob=" + PERSONA["birthDate"])
    code = log_scan.main(["--deployment", DEPLOYMENT, "--since", "10", "--region", REGION])
    out = capsys.readouterr().out
    assert code == 1
    assert "birth_date" in out
    assert PERSONA["birthDate"] not in out


def test_other_deployments_ignored(aws):
    put_log(aws, "/aws/lambda/careconnect-other-01-verify", "Maya Okafor")
    assert run_scan(aws) == {}


# ------------------------------------------------------------------ teardown scan (7.2)

def tags(module="08-ehr-data"):
    return {"project": "careconnect", "careconnect:deployment": DEPLOYMENT, "careconnect:module": module}


def test_empty_account_passes(aws):
    assert teardown_scan.scan(aws, DEPLOYMENT, None) == []


def test_leftovers_found(aws):
    kms = aws.client("kms")
    key = kms.create_key(Tags=[{"TagKey": k, "TagValue": v} for k, v in tags().items()])["KeyMetadata"]["Arn"]
    aws.client("logs").create_log_group(logGroupName=f"/aws/lambda/careconnect-{DEPLOYMENT}-08-ehr")
    aws.client("ssm").put_parameter(Name=f"/careconnect/{DEPLOYMENT}/08-ehr-data/ehr_function_name", Value="x", Type="String")
    remaining = teardown_scan.scan(aws, DEPLOYMENT, None)
    assert key in remaining
    assert f"log group /aws/lambda/careconnect-{DEPLOYMENT}-08-ehr" in remaining
    assert f"ssm parameter /careconnect/{DEPLOYMENT}/08-ehr-data/ehr_function_name" in remaining


def test_kms_pending_deletion_ignored(aws):
    kms = aws.client("kms")
    key = kms.create_key(Tags=[{"TagKey": k, "TagValue": v} for k, v in tags().items()])["KeyMetadata"]["KeyId"]
    kms.schedule_key_deletion(KeyId=key, PendingWindowInDays=7)
    assert teardown_scan.scan(aws, DEPLOYMENT, None) == []


def test_module_filter(aws):
    aws.client("ssm").put_parameter(Name=f"/careconnect/{DEPLOYMENT}/01-front-door/x", Value="x", Type="String")
    assert teardown_scan.scan(aws, DEPLOYMENT, "08-ehr-data") == []
    assert teardown_scan.scan(aws, DEPLOYMENT, "01-front-door")


class FakeEvents:
    def __init__(self, sources):
        self.sources = sources

    def list_event_sources(self, NamePrefix, NextToken=None):
        return {"EventSources": [s for s in self.sources if s["Name"].startswith(NamePrefix)]}


def test_partner_event_sources_found_by_name_and_state():
    base = "aws.partner/genesys.com/cloud/aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee/"
    events = FakeEvents([
        {"Name": base + f"careconnect-{DEPLOYMENT}-02-events", "State": "ACTIVE"},
        {"Name": base + f"careconnect-{DEPLOYMENT}-02-old", "State": "DELETED"},
        {"Name": base + "careconnect-other-02-events", "State": "ACTIVE"},
        {"Name": base + "someone-elses-source", "State": "PENDING"},
    ])
    assert teardown_scan.partner_event_sources(events, DEPLOYMENT, None) == [
        f"partner event source {base}careconnect-{DEPLOYMENT}-02-events (ACTIVE)"]
    assert teardown_scan.partner_event_sources(events, DEPLOYMENT, "08-ehr-data") == []
    assert len(teardown_scan.partner_event_sources(events, DEPLOYMENT, "02-event-streaming")) == 1


def test_iam_policy_is_read_only():  # 7.3
    policy = json.loads((REPO_ROOT / "scripts" / "release" / "iam-policy.json").read_text())
    actions = [a for s in policy["Statement"] for a in s["Action"]]
    # Simulate (IAM policy simulator) and Lookup (CloudTrail Event history) only read.
    assert all(a.split(":")[1].startswith(("Describe", "Get", "List", "Filter", "Lookup", "Simulate")) for a in actions)
    assert not any("*" in a for a in actions)
