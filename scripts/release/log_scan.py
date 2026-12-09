#!/usr/bin/env python3
"""No patient data in logs (eval E14). Release tier: runs against a deployed sandbox.

Builds a list of sensitive tokens from the scenario pack's synthetic patients
(names, birth dates, phone numbers, street addresses, postal codes, medication,
condition and diagnostic report text), reads CareConnect log groups for a time window, and
reports any log event that contains one. Matches are reported by log group,
stream and token *type* only. Token values are never printed.

Usage:
    uv run scripts/release/log_scan.py --deployment demo --since 60
    uv run scripts/release/log_scan.py --deployment demo --module 01-front-door --since 30

Uses the default AWS credential chain. Read-only permissions are enough
(scripts/release/iam-policy.json).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _common import EXIT_FINDINGS, EXIT_OK, REPO_ROOT, fail_usage  # noqa: E402

MIN_TOKEN_LENGTH = 3
TRIVIAL = {"00000", "us", "ma"}


def tokens_from_pack(pack: str) -> dict[str, set[str]]:
    """Return {token_type: {values}} from the pack's synthetic FHIR data."""
    data_dir = REPO_ROOT / "journey" / pack / "data" / "fhir"
    tokens: dict[str, set[str]] = {k: set() for k in ("name", "birth_date", "phone", "address", "postal_code", "medication", "condition")}
    for path in sorted(data_dir.glob("*.json")):
        bundle = json.loads(path.read_text(encoding="utf-8"))
        for entry in bundle["entry"]:
            r = entry["resource"]
            kind = r["resourceType"]
            if kind == "Patient":
                for name in r.get("name", []):
                    parts = [*name.get("given", []), name.get("family", "")]
                    tokens["name"].update(p for p in parts if p)
                    tokens["name"].add(" ".join(p for p in parts if p))
                if r.get("birthDate"):
                    tokens["birth_date"].add(r["birthDate"])
                for t in r.get("telecom", []):
                    tokens["phone"].add(t.get("value", ""))
                    tokens["phone"].add(re.sub(r"\D", "", t.get("value", "")))
                for a in r.get("address", []):
                    tokens["address"].update(a.get("line", []))
                    tokens["postal_code"].add(a.get("postalCode", ""))
            elif kind == "MedicationRequest":
                tokens["medication"].add(r.get("medicationCodeableConcept", {}).get("text", ""))
            elif kind == "Condition":
                tokens["condition"].add(r.get("code", {}).get("text", ""))
            elif kind == "DiagnosticReport":
                # Clinical text in the same bucket as conditions: the report's name and coding displays.
                code = r.get("code", {})
                tokens["condition"].add(code.get("text", ""))
                tokens["condition"].update(c.get("display", "") for c in code.get("coding", []))
    return {k: {v for v in vals if len(v) >= MIN_TOKEN_LENGTH and v.lower() not in TRIVIAL} for k, vals in tokens.items()}


def compile_patterns(tokens: dict[str, set[str]]) -> list[tuple[str, re.Pattern]]:
    patterns = []
    for kind, values in tokens.items():
        if values:
            alternation = "|".join(re.escape(v) for v in sorted(values, key=len, reverse=True))
            patterns.append((kind, re.compile(rf"(?<![\w-])(?:{alternation})(?![\w-])", re.IGNORECASE)))
    return patterns


def agentcore_prefix(deployment: str, number: str = "") -> str:
    """AgentCore runtime log groups. Runtime names use underscores: careconnect_<deployment>_<NN>_<name>."""
    base = f"/aws/bedrock-agentcore/runtimes/careconnect_{deployment.replace('-', '_')}_"
    return base + (f"{number}_" if number else "")


def log_group_prefixes(deployment: str, module: str | None) -> list[str]:
    if module:
        number = module.split("-", 1)[0]
        return [f"/aws/lambda/careconnect-{deployment}-{number}-", f"/careconnect/{deployment}/{module}/",
                agentcore_prefix(deployment, number)]
    return [f"/aws/lambda/careconnect-{deployment}-", f"/careconnect/{deployment}/", agentcore_prefix(deployment)]


def scan(logs_client, prefixes: list[str], patterns, since_ms: int) -> Counter:
    """Return Counter of (log_group, log_stream, token_type) -> matches."""
    findings: Counter = Counter()
    for prefix in prefixes:
        for page in logs_client.get_paginator("describe_log_groups").paginate(logGroupNamePrefix=prefix):
            for group in page["logGroups"]:
                name = group["logGroupName"]
                for events in logs_client.get_paginator("filter_log_events").paginate(logGroupName=name, startTime=since_ms):
                    for event in events["events"]:
                        for kind, pattern in patterns:
                            if pattern.search(event["message"]):
                                findings[(name, event.get("logStreamName", "?"), kind)] += 1
    return findings


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--module", help="limit to one module, for example 01-front-door")
    parser.add_argument("--since", type=int, default=60, help="minutes to look back (default 60)")
    parser.add_argument("--pack", default="careconnect-health")
    parser.add_argument("--region")
    args = parser.parse_args(argv)

    tokens = tokens_from_pack(args.pack)
    if not any(tokens.values()):
        return fail_usage(f"no synthetic data found for pack '{args.pack}'")
    patterns = compile_patterns(tokens)
    since_ms = int((time.time() - args.since * 60) * 1000)
    client = boto3.client("logs", region_name=args.region) if args.region else boto3.client("logs")

    findings = scan(client, log_group_prefixes(args.deployment, args.module), patterns, since_ms)
    if findings:
        print("Patient data found in logs (E14). Values are not shown:")
        for (group, stream, kind), count in sorted(findings.items()):
            print(f"  {group} {stream}: {kind} x{count}")
        return EXIT_FINDINGS
    print(f"E14 pass: no patient data in CareConnect logs for the last {args.since} minutes")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
