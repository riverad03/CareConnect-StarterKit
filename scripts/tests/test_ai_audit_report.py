"""Tests for scripts/release/ai_audit_report.py (12-governance Requirement 11). No AWS or Genesys calls."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "release"))
import ai_audit_report as report  # noqa: E402

# ARN shapes with a placeholder account; the report matches on the role-name part.
ROLE = "arn:aws:sts::ACCOUNT:assumed-role/careconnect-demo-07-assist/fn"
USER = "arn:aws:iam::ACCOUNT:user/builder"


def trail_event(name, request_id, caller, event_type="AwsApiCall"):
    return {"CloudTrailEvent": json.dumps({"eventName": name, "requestID": request_id, "eventType": event_type,
                                           "userIdentity": {"arn": caller}})}


def record(request_id, **overrides):
    r = {"schema_version": "1", "record_id": "a" * 32, "module": "07-agent-assist", "purpose": "suggest",
         "guardrail": "masked", "outcome": "ok", "bedrock_request_id": request_id}
    r.update(overrides)
    return r


def test_parse_records_skips_non_records():
    messages = [json.dumps(record("r1")), "not json", json.dumps({"other": 1})]
    assert [r["bedrock_request_id"] for r in report.parse_records(messages)] == ["r1"]


def test_parse_trail_keeps_api_calls_only():
    calls = report.parse_trail([
        trail_event("Converse", "r1", ROLE),
        trail_event("ConverseStream", "r2", ROLE, event_type="AwsServiceEvent"),  # stream completion, not a call
        trail_event("ListGuardrails", "r3", ROLE),
    ])
    assert [c["request_id"] for c in calls] == ["r1"]


def test_reconcile_flags_careconnect_calls_without_records():
    calls = report.parse_trail([trail_event("Converse", "r1", ROLE), trail_event("Converse", "r2", ROLE),
                                trail_event("Converse", "r3", USER)])
    result = report.reconcile([record("r1"), record("r3")], calls, "demo")
    assert result == {"calls": 3, "careconnect_calls": 2, "matched": 2, "unaudited": ["r2"]}


def test_other_deployments_are_not_careconnect_calls():
    assert not report.is_careconnect_role(ROLE.replace("careconnect-demo-", "careconnect-other-"), "demo")


def test_genesys_entries_counted_and_attributed():
    entries = [
        {"serviceName": "Integrations", "entityType": "Action", "action": "Create", "entity": {"name": "CareConnect EHR - verify (demo)"}},
        {"serviceName": "Integrations", "entityType": "Action", "action": "Update", "entity": {"name": "Someone else's"}, "client": {"id": "cc-client"}},
        {"serviceName": "Architect", "entityType": "Flow", "action": "Publish", "entity": {"name": "Other flow"}},
    ]
    summary = report.summarize_genesys(entries, "demo", "cc-client")
    assert sum(summary["all"].values()) == 3 and sum(summary["careconnect"].values()) == 2


def test_summaries_hold_no_text():
    summary = report.summarize_records([record("r1"), record("r2", guardrail="blocked", outcome="blocked")])
    assert summary["guardrail"] == {"masked": 1, "blocked": 1}
    assert set(summary) == {"module/purpose", "guardrail", "outcome"}
