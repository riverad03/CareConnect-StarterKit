#!/usr/bin/env python3
"""List, or with --apply disconnect, test chats waiting in the deployment's CareConnect queues.

Use it after a crashed harness run and before a hands-on call, so the call is the only one
waiting. Only conversations waiting in one of module 01's queues with no agent connected
are touched. Run it without --apply first to see what would be disconnected.

Prints conversation IDs, media types and counts only. Exits 0.

Usage:
    uv run scripts/release/clear_queues.py --deployment demo --region <aws-region> --genesys-region <genesys-region>
    uv run scripts/release/clear_queues.py --deployment demo --region <aws-region> --genesys-region <genesys-region> --apply
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import EXIT_OK  # noqa: E402
from _queues import GenesysApi, disconnect, media_of, open_in_queues, queue_ids, waiting_in  # noqa: E402


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--region", help="AWS Region")
    parser.add_argument("--genesys-region", required=True, help="Genesys Cloud region of the org (for example us-west-2)")
    parser.add_argument("--hours", type=float, default=48, help="look back this many hours (default 48)")
    parser.add_argument("--apply", action="store_true", help="disconnect; without it, only list")
    args = parser.parse_args(argv)

    import boto3

    session = boto3.session.Session(region_name=args.region) if args.region else boto3.session.Session()
    queues = set(queue_ids(session, args.deployment).values())
    api = GenesysApi(session, args.deployment, args.genesys_region)
    since = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    found = [cid for cid, _ in open_in_queues(api, queues, since)]
    waiting = []
    for cid in found:
        try:
            conv = api("GET", f"/api/v2/conversations/{cid}")
        except Exception as exc:  # noqa: BLE001 - report the code only
            print(f"  skip {cid}: {getattr(exc, 'code', type(exc).__name__)}")
            continue
        if waiting_in(conv, queues):
            waiting.append((cid, media_of(conv)))
    print(f"waiting with no agent: {len(waiting)} of {len(found)} open conversations in the CareConnect queues")
    media = dict(waiting)
    for cid, outcome in disconnect(api, [c for c, _ in waiting], queues, apply=args.apply):
        print(f"  {outcome} {cid} ({media[cid]})")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
