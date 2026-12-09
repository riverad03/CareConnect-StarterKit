"""Try module 11 on its own: write three sample rows to the data lake, then run one ready-made query.

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m ingest.try_it --deployment <d> --region <aws-region> [--query ava_containment] [--wait 60]

The rows are built from schemas/examples/curated_conversation.*.json (synthetic,
no patient data), with new conversation IDs and times in the last hour. Each is
filtered and validated against curated_conversation, as the ingest function
does, and written to s3://<lake_bucket>/curated/dt=<day>/<conversation_id>.json
(the bucket's default encryption, the module's KMS key, applies). Then one of
the module's named Athena queries runs in its workgroup.

No Genesys Cloud call is made: this stands in for the hourly ingest, so you can
see the lake and the queries without conversations in your org.
Prints conversation IDs, the object prefix and counts only. Settings come from
module 11's SSM outputs (/careconnect/<d>/11-lakehouse-analytics/).
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib.contracts import InvalidInput, filter_to_schema, validate

from .mapping import object_key

MODULE = "11-lakehouse-analytics"
SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
# Two examples, three rows: a contained AVA conversation (twice) and a handoff.
EXAMPLES = ("contained", "handoff", "contained")
DONE = {"SUCCEEDED", "FAILED", "CANCELLED"}


def outputs(session: Any, deployment: str, module: str) -> dict[str, str]:
    """The module's published SSM outputs, keyed by the last path segment."""
    ssm = session.client("ssm")
    kwargs: dict[str, Any] = {"Path": f"/careconnect/{deployment}/{module}", "Recursive": False}
    values: dict[str, str] = {}
    while True:
        page = ssm.get_parameters_by_path(**kwargs)
        for parameter in page.get("Parameters", []):
            values[parameter["Name"].rsplit("/", 1)[-1]] = parameter["Value"]
        if not page.get("NextToken"):
            return values
        kwargs["NextToken"] = page["NextToken"]


def _iso(moment: datetime, millis: bool = True) -> str:
    text = moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")
    return (text[:-3] if millis else text[:-7]) + "Z"


def build_rows(now: datetime) -> list[dict]:
    """Three curated rows from the schema examples: new IDs, recent times, validated."""
    schema = json.loads((SCHEMAS / "curated_conversation.schema.json").read_text(encoding="utf-8"))
    rows = []
    for index, name in enumerate(EXAMPLES):
        example = json.loads((SCHEMAS / "examples" / f"curated_conversation.{name}.json").read_text(encoding="utf-8"))
        row = copy.deepcopy(example)
        old_start = datetime.fromisoformat(example["conversation_start"].replace("Z", "+00:00"))
        old_end = datetime.fromisoformat(example["conversation_end"].replace("Z", "+00:00"))
        start = now - timedelta(minutes=10 * (index + 1))
        row.update(conversation_id=str(uuid.uuid4()), conversation_start=_iso(start),
                   conversation_end=_iso(start + (old_end - old_start)), ingested_at=_iso(now, millis=False))
        row = filter_to_schema(schema, row)
        validate(schema, row)
        rows.append(row)
    return rows


def run_query(athena: Any, query_id: str, workgroup: str, wait: float, sleep: Callable[[float], None] = time.sleep) -> tuple[str, int]:
    """(final state, result rows without the header)."""
    sql = athena.get_named_query(NamedQueryId=query_id)["NamedQuery"]["QueryString"]
    execution = athena.start_query_execution(QueryString=sql, WorkGroup=workgroup)["QueryExecutionId"]
    deadline = time.monotonic() + wait
    state = "QUEUED"
    while True:
        state = athena.get_query_execution(QueryExecutionId=execution)["QueryExecution"]["Status"]["State"]
        if state in DONE or time.monotonic() >= deadline:
            break
        sleep(1)
    if state != "SUCCEEDED":
        return state, 0
    count, kwargs = 0, {"QueryExecutionId": execution}
    while True:
        page = athena.get_query_results(**kwargs)
        count += len(page["ResultSet"]["Rows"])
        if not page.get("NextToken"):
            return state, max(count - 1, 0)
        kwargs["NextToken"] = page["NextToken"]


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print,
        now: Optional[datetime] = None, sleep: Callable[[float], None] = time.sleep) -> int:
    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    found = outputs(session, args.deployment, MODULE)
    missing = [k for k in ("lake_bucket", "athena_workgroup", "named_query_ids") if not found.get(k)]
    if missing:
        out(f"module 11 isn't deployed for {args.deployment} (missing outputs: {', '.join(missing)}): "
            f"run scripts/try.py {MODULE}")
        return 2
    queries = json.loads(found["named_query_ids"])
    if args.query not in queries:
        out(f"unknown query '{args.query}' (one of: {', '.join(sorted(queries))})")
        return 1

    try:
        rows = build_rows(now or datetime.now(timezone.utc))
    except InvalidInput as exc:   # field paths and rule names only
        out(f"a sample row doesn't match curated_conversation: {exc}")
        return 1
    s3 = session.client("s3")
    for row in rows:
        # No SSE arguments: the bucket's default encryption (the module's KMS key) applies.
        s3.put_object(Bucket=found["lake_bucket"], Key=object_key(row), ContentType="application/json",
                      Body=json.dumps(row, separators=(",", ":"), sort_keys=True).encode())
    prefixes = sorted({object_key(row).rsplit("/", 1)[0] for row in rows})
    out(f"wrote {len(rows)} rows to s3://{found['lake_bucket']}/{', '.join(prefixes)}/")
    out("conversation IDs: " + ", ".join(row["conversation_id"] for row in rows))

    state, count = run_query(session.client("athena"), queries[args.query], found["athena_workgroup"], args.wait, sleep)
    out(f"query {args.query}: {state}, {count} result rows")
    return 0 if state == "SUCCEEDED" else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the module is deployed in")
    parser.add_argument("--query", default="ava_containment", help="named query to run (default: ava_containment)")
    parser.add_argument("--wait", type=float, default=60, help="seconds to wait for the query")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
