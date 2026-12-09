#!/usr/bin/env python3
"""AI activity report across AWS and Genesys Cloud (12-governance Requirement 11). Read-only.

Combines, for one deployment and time window:
  1. AI action records from module 12's audit log group (one per governed call)
  2. Amazon Bedrock Converse / InvokeModel calls recorded by CloudTrail
     (management events; the account's Event history keeps 90 days)
  3. Genesys Cloud Audit API entries for AI-related services

A Bedrock call made by a CareConnect role (careconnect-<deployment>-*) with no
matching AI action record bypassed the governed helper: it's listed as
"unaudited" and the script exits 1. Calls by other identities (for example
you running the E10 harness) are counted, and matched when they went through
the helper.

AI Control Plane has no public API (checked 28 Oct 2026); its configuration is
a manual step documented in modules/12-governance/README.md.

Prints counts, IDs, actions and outcomes only. Never prompt or response text,
and never credentials.

Note: CloudTrail can take several minutes to show new events.

Usage:
    uv run scripts/release/ai_audit_report.py --deployment demo --since 120 --region us-west-2
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
from _common import EXIT_FINDINGS, EXIT_OK  # noqa: E402

GENESYS_AI_SERVICES = ["GenesysCloudCopilot", "Knowledge", "Integrations", "Architect"]
BEDROCK_EVENTS = ("Converse", "ConverseStream", "InvokeModel", "InvokeModelWithResponseStream")


# --------------------------------------------------------------------------- pure

def parse_records(messages: Iterable[str]) -> list[dict]:
    records = []
    for message in messages:
        try:
            record = json.loads(message)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("schema_version") == "1" and "record_id" in record:
            records.append(record)
    return records


def parse_trail(events: Iterable[dict]) -> list[dict]:
    """Bedrock API calls from CloudTrail LookupEvents results: request ID, event, caller ARN."""
    calls = []
    for event in events:
        detail = json.loads(event.get("CloudTrailEvent", "{}"))
        if detail.get("eventType") != "AwsApiCall" or detail.get("eventName") not in BEDROCK_EVENTS:
            continue
        calls.append({"request_id": detail.get("requestID"), "event": detail["eventName"],
                      "caller": detail.get("userIdentity", {}).get("arn", "")})
    return calls


def is_careconnect_role(caller_arn: str, deployment: str) -> bool:
    return f":assumed-role/careconnect-{deployment}-" in caller_arn


def reconcile(records: list[dict], calls: list[dict], deployment: str) -> dict:
    audited_ids = {r.get("bedrock_request_id") for r in records if r.get("bedrock_request_id")}
    unaudited = [c for c in calls if is_careconnect_role(c["caller"], deployment) and c["request_id"] not in audited_ids]
    return {
        "calls": len(calls),
        "careconnect_calls": sum(is_careconnect_role(c["caller"], deployment) for c in calls),
        "matched": sum(c["request_id"] in audited_ids for c in calls),
        "unaudited": [c["request_id"] for c in unaudited],
    }


def summarize_records(records: list[dict]) -> dict[str, Counter]:
    return {
        "module/purpose": Counter(f"{r['module']}/{r['purpose']}" for r in records),
        "guardrail": Counter(r["guardrail"] for r in records),
        "outcome": Counter(r["outcome"] for r in records),
    }


def summarize_genesys(entries: list[dict], deployment: str, client_id: Optional[str]) -> dict[str, Counter]:
    by_service: Counter = Counter()
    careconnect: Counter = Counter()
    for e in entries:
        key = f"{e.get('serviceName')}/{e.get('entityType')}/{e.get('action')}"
        by_service[key] += 1
        name = (e.get("entity") or {}).get("name") or ""
        actor = (e.get("client") or {}).get("id")
        if name.endswith(f"({deployment})") or (client_id and actor == client_id):
            careconnect[key] += 1
    return {"all": by_service, "careconnect": careconnect}


# --------------------------------------------------------------------------- gathering

def gather_records(session, deployment: str, since: datetime) -> list[dict]:
    group = f"/careconnect/{deployment}/12-governance/ai-actions"
    logs = session.client("logs")
    messages: list[str] = []
    try:
        for page in logs.get_paginator("filter_log_events").paginate(logGroupName=group, startTime=int(since.timestamp() * 1000)):
            messages.extend(e["message"] for e in page["events"])
    except logs.exceptions.ResourceNotFoundException:
        return []
    return parse_records(messages)


def gather_trail(session, since: datetime) -> list[dict]:
    events: list[dict] = []
    paginator = session.client("cloudtrail").get_paginator("lookup_events")
    for page in paginator.paginate(LookupAttributes=[{"AttributeKey": "EventSource", "AttributeValue": "bedrock.amazonaws.com"}],
                                   StartTime=since, EndTime=datetime.now(timezone.utc)):
        events.extend(page["Events"])
    return parse_trail(events)


def gather_genesys(session, deployment: str, since: datetime, region: str) -> tuple[list[dict], Optional[str], str]:
    """Audit entries for AI-related services, the CareConnect client ID, and a status note."""
    sys.path.insert(0, str(REPO / "shared" / "python"))
    from careconnect_lib.genesys import GenesysClient, GenesysError  # noqa: PLC0415

    secret_name = f"careconnect/{deployment}/genesys-oauth"
    try:
        value = json.loads(session.client("secretsmanager").get_secret_value(SecretId=secret_name)["SecretString"])
    except Exception as exc:  # noqa: BLE001 - report the type only
        return [], None, f"skipped: Genesys credentials not available ({type(exc).__name__})"
    client = GenesysClient(region, secret_name, credentials=lambda _: (value["client_id"], value["client_secret"]))
    end = datetime.now(timezone.utc)
    interval = f"{since:%Y-%m-%dT%H:%M:%S.000Z}/{end:%Y-%m-%dT%H:%M:%S.000Z}"
    entries: list[dict] = []
    for service in GENESYS_AI_SERVICES:
        try:
            result = client.post("/api/v2/audits/query/realtime", {"interval": interval, "serviceName": service, "pageSize": 100},
                                 operation="audit_query") or {}
        except GenesysError as exc:
            return entries, value["client_id"], f"partial: {service} query failed (HTTP {exc.status})"
        for e in result.get("entities", []):
            e.setdefault("serviceName", service)
            entries.append(e)
    return entries, value["client_id"], "ok"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--since", type=int, default=120, help="minutes to look back (default 120)")
    parser.add_argument("--region", help="AWS Region (and Genesys Cloud region, unless --genesys-region)")
    parser.add_argument("--genesys-region")
    args = parser.parse_args(argv)

    import boto3

    session = boto3.session.Session(region_name=args.region) if args.region else boto3.session.Session()
    since = datetime.now(timezone.utc) - timedelta(minutes=args.since)

    records = gather_records(session, args.deployment, since)
    calls = gather_trail(session, since)
    result = reconcile(records, calls, args.deployment)
    entries, client_id, genesys_status = gather_genesys(session, args.deployment, since, args.genesys_region or session.region_name)

    print(f"AI audit report for {args.deployment}, last {args.since} minutes")
    print(f"AWS: {len(records)} AI action record(s)")
    for label, counts in summarize_records(records).items():
        if counts:
            print(f"  {label}: " + ", ".join(f"{k} x{v}" for k, v in sorted(counts.items())))
    print(f"CloudTrail: {result['calls']} Bedrock call(s), {result['careconnect_calls']} by CareConnect roles, "
          f"{result['matched']} matched to a record")
    print(f"Genesys Cloud audit ({genesys_status}): {len(entries)} entr(ies) in {', '.join(GENESYS_AI_SERVICES)}")
    for label, counts in summarize_genesys(entries, args.deployment, client_id).items():
        if counts:
            print(f"  {label}: " + ", ".join(f"{k} x{v}" for k, v in sorted(counts.items())))
    if result["unaudited"]:
        print(f"UNAUDITED: {len(result['unaudited'])} Bedrock call(s) by CareConnect roles bypassed the governed helper:")
        for request_id in result["unaudited"]:
            print(f"  {request_id}")
        return EXIT_FINDINGS
    print("No unaudited CareConnect model calls")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
