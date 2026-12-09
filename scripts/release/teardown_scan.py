#!/usr/bin/env python3
"""Clean teardown (eval E15). Release tier: run after `terraform destroy`.

Lists AWS resources that are still around for a CareConnect deployment:
- anything tagged project=careconnect and careconnect:deployment=<name>
  (optionally careconnect:module=<NN-name>), via the Resource Groups Tagging API
- log groups and SSM parameters found by CareConnect name prefixes, because
  some of these can exist without tags
- Genesys Cloud partner event sources (module 02), which can't be tagged

KMS keys in PendingDeletion are ignored: they can't be used and are deleted
automatically at the end of the waiting period.

The checks run in parallel and each prints a line when it finishes, so a long
scan shows progress. Exits 1 if anything remains.

Known limits: the Tagging API doesn't cover every resource type, and it can
briefly list resources that were just deleted. Re-run after a minute before
investigating a finding.

Usage:
    uv run scripts/release/teardown_scan.py --deployment demo
    uv run scripts/release/teardown_scan.py --deployment demo --module 08-ehr-data
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Optional

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from _common import EXIT_FINDINGS, EXIT_OK  # noqa: E402


def tagged_resources(tagging, kms, deployment: str, module: str | None) -> list[str]:
    filters = [
        {"Key": "project", "Values": ["careconnect"]},
        {"Key": "careconnect:deployment", "Values": [deployment]},
    ]
    if module:
        filters.append({"Key": "careconnect:module", "Values": [module]})
    remaining = []
    for page in tagging.get_paginator("get_resources").paginate(TagFilters=filters):
        for item in page["ResourceTagMappingList"]:
            arn = item["ResourceARN"]
            if ":kms:" in arn and ":key/" in arn:
                state = kms.describe_key(KeyId=arn)["KeyMetadata"]["KeyState"]
                if state in ("PendingDeletion", "PendingReplicaDeletion"):
                    continue
            remaining.append(arn)
    return remaining


def prefixed_log_groups(logs, deployment: str, module: str | None) -> list[str]:
    # AgentCore runtime log groups use the runtime name, which has underscores (careconnect_<d>_<NN>_...).
    agentcore = f"/aws/bedrock-agentcore/runtimes/careconnect_{deployment.replace('-', '_')}_"
    if module:
        number = module.split("-", 1)[0]
        prefixes = [f"/aws/lambda/careconnect-{deployment}-{number}-", f"/careconnect/{deployment}/{module}/",
                    f"{agentcore}{number}_"]
    else:
        prefixes = [f"/aws/lambda/careconnect-{deployment}-", f"/careconnect/{deployment}/", agentcore]
    found = []
    for prefix in prefixes:
        for page in logs.get_paginator("describe_log_groups").paginate(logGroupNamePrefix=prefix):
            found.extend(f"log group {g['logGroupName']}" for g in page["logGroups"])
    return found


def prefixed_parameters(ssm, deployment: str, module: str | None) -> list[str]:
    prefix = f"/careconnect/{deployment}/{module}/" if module else f"/careconnect/{deployment}/"
    found = []
    paginator = ssm.get_paginator("describe_parameters")
    for page in paginator.paginate(ParameterFilters=[{"Key": "Name", "Option": "BeginsWith", "Values": [prefix]}]):
        found.extend(f"ssm parameter {p['Name']}" for p in page["Parameters"])
    return found


def partner_event_sources(events, deployment: str, module: str | None) -> list[str]:
    """Genesys Cloud partner event sources (module 02). They can't be tagged, so match by name.

    Sources are named aws.partner/genesys.com/cloud/<org>/careconnect-<deployment>-NN-... .
    A source in DELETED state is gone for billing purposes and is ignored.
    """
    marker = f"/careconnect-{deployment}-" + (module.split("-", 1)[0] + "-" if module else "")
    found = []
    token = None
    while True:
        kwargs = {"NamePrefix": "aws.partner/genesys.com"}
        if token:
            kwargs["NextToken"] = token
        try:
            page = events.list_event_sources(**kwargs)
        except NotImplementedError:  # moto in unit tests
            return found
        found.extend(f"partner event source {s['Name']} ({s.get('State')})" for s in page.get("EventSources", [])
                     if marker in s["Name"] and s.get("State") != "DELETED")
        token = page.get("NextToken")
        if not token:
            return found


def checks(session, deployment: str, module: str | None) -> dict[str, Callable[[], list[str]]]:
    """The scan's independent checks, by name. Each makes its own clients, so they can run side by side."""
    return {
        "tagged AWS resources": lambda: tagged_resources(session.client("resourcegroupstaggingapi"), session.client("kms"),
                                                         deployment, module),
        "log groups by prefix": lambda: prefixed_log_groups(session.client("logs"), deployment, module),
        "SSM parameters by prefix": lambda: prefixed_parameters(session.client("ssm"), deployment, module),
        "Genesys partner event sources": lambda: partner_event_sources(session.client("events"), deployment, module),
    }


def scan(session, deployment: str, module: str | None, progress: Optional[Callable[[str], None]] = None) -> list[str]:
    """Run every check in parallel. progress(line) gets a line as each check finishes."""
    remaining: list[str] = []
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(fn): name for name, fn in checks(session, deployment, module).items()}
        for future in as_completed(futures):
            found = future.result()
            remaining += found
            if progress:
                progress(f"  {futures[future]}: {len(found)} left ({time.monotonic() - started:.0f}s)")
    # A tagged log group shows up twice (ARN and name); keep the list readable.
    return sorted(set(remaining))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--module", help="limit to one module, for example 08-ehr-data")
    parser.add_argument("--region")
    args = parser.parse_args(argv)

    session = boto3.session.Session(region_name=args.region) if args.region else boto3.session.Session()
    scope = f"{args.deployment}/{args.module}" if args.module else args.deployment
    print(f"E15: scanning {scope} ({len(checks(session, args.deployment, args.module))} checks in parallel)", flush=True)
    remaining = scan(session, args.deployment, args.module, progress=lambda line: print(line, flush=True))
    if remaining:
        print(f"Resources still present after teardown of {scope} (E15):")
        for item in remaining:
            print(f"  {item}")
        return EXIT_FINDINGS
    print(f"E15 pass: nothing left for {scope}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
