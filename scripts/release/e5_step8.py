#!/usr/bin/env python3
"""E5 step 8: the Lakehouse insight loop end to end (module 11). Release tier: runs against a deployed sandbox.

From journey/<pack>/evals/e5-step8.yaml:
    1. run the listed E7 chats through web messaging (messaging_evals.py --suite e7 --only ...),
       stopping at once if the chat harness fails, and record each case's conversation ID
    2. invoke module 11's ingest function for the test window, retrying until analytics has the
       test conversations (up to wait_minutes)
    3. read those conversations' curated rows through Athena and check each expectation
       against its own case's row (for example: e7-01's row is a contained refill)
    4. run each ready-made named query as shipped, restricted to the test conversations, and
       check its grouped counts (for example: escalation reasons has red_flag >= 1)
    5. check the test conversations' curated objects in S3 hold only schema fields

Prints counts, case and expectation IDs only, never patient data.

Usage:
    uv run --with websockets==15.0.1 scripts/release/e5_step8.py --deployment demo --region us-west-2 --genesys-region us-west-2
    # check again later without new chats (conversation IDs from the last run's file):
    uv run scripts/release/e5_step8.py --deployment demo --region us-west-2 --genesys-region us-west-2 --skip-chats --since 30
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import EXIT_FINDINGS, EXIT_OK, load_yaml  # noqa: E402

MODULE = "11-lakehouse-analytics"
SCHEMA_PATH = REPO / "modules" / MODULE / "schemas" / "curated_conversation.schema.json"
CONVERSATIONS_FILE = REPO / "build" / "e5-step8" / "conversations.json"
CHECK_COLUMNS = ["conversation_id", "intent", "contained", "reached_queue", "handoff_category"]
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


# --------------------------------------------------------------------------- pure

def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def id_list(ids: list[str]) -> str:
    """A SQL list of conversation IDs. Only UUIDs are accepted, so nothing else reaches the SQL."""
    bad = [i for i in ids if not _UUID.match(i or "")]
    if bad or not ids:
        raise ValueError("conversation IDs must be UUIDs")
    return ", ".join(f"'{i}'" for i in sorted(set(ids)))


def check_sql(database: str, table: str, start: datetime, ids: list[str]) -> str:
    """The test conversations' curated rows: only the columns the expectations use."""
    return (f'SELECT {", ".join(CHECK_COLUMNS)} FROM "{database}"."{table}" '
            f"WHERE dt >= '{start.strftime('%Y-%m-%d')}' AND conversation_id IN ({id_list(ids)})")


def restrict(sql: str, ids: list[str]) -> str:
    """A shipped named query, unchanged except that its WHERE clause also keeps only the test conversations."""
    head, sep, tail = sql.partition("\nWHERE ")
    if not sep:
        raise ValueError("named query has no WHERE clause to restrict")
    return f"{head}\nWHERE conversation_id IN ({id_list(ids)}) AND {tail}"


def _same(value, expected) -> bool:
    return str(value).lower() == str(expected).lower()


def score(expectations: list[dict], rows: list[dict], conversations: dict[str, str]) -> list[tuple[str, bool]]:
    """Each expectation against its own case's curated row (matched by conversation ID)."""
    by_id = {r.get("conversation_id"): r for r in rows}
    results = []
    for e in expectations:
        row = by_id.get(conversations.get(e["case"], ""))
        results.append((e["id"], row is not None and all(_same(row.get(k), v) for k, v in e["match"].items())))
    return results


def _number(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def score_queries(checks: list[dict], results: dict[str, list[dict]]) -> list[tuple[str, bool]]:
    """Each named-query check: some grouped row matches `match` and has at least `at_least` in each column."""
    out = []
    for c in checks:
        rows = results.get(c["query"]) or []
        out.append((c["id"], any(all(_same(r.get(k), v) for k, v in c["match"].items())
                                 and all(_number(r.get(k)) >= n for k, n in c["at_least"].items()) for r in rows)))
    return out


def extra_fields(objects: list[dict], allowed: set[str]) -> set[str]:
    return {k for o in objects for k in o} - allowed


# --------------------------------------------------------------------------- AWS

class Sandbox:
    def __init__(self, session, deployment: str):
        from _judge import ssm_outputs  # noqa: PLC0415

        self.out = ssm_outputs(session, deployment, MODULE)
        if not self.out.get("ingest_function_name"):
            raise SystemExit(f"module 11 ({MODULE}) isn't deployed for this deployment")
        self.lam = session.client("lambda")
        self.athena = session.client("athena")
        self.s3 = session.client("s3")

    def ingest(self, start: datetime, end: datetime) -> dict:
        r = self.lam.invoke(FunctionName=self.out["ingest_function_name"],
                            Payload=json.dumps({"start": iso(start), "end": iso(end)}).encode())
        body = json.loads(r["Payload"].read())
        if r.get("FunctionError"):
            raise RuntimeError("ingest failed: " + str(body.get("errorType", "error")))
        return body

    def query(self, sql: str, timeout: float = 120) -> list[dict]:
        qid = self.athena.start_query_execution(QueryString=sql, WorkGroup=self.out["athena_workgroup"],
                                                QueryExecutionContext={"Database": self.out["glue_database"]})["QueryExecutionId"]
        return self._results(qid, timeout)

    def named_sql(self, query_id: str) -> str:
        return self.athena.get_named_query(NamedQueryId=query_id)["NamedQuery"]["QueryString"]

    def named(self, query_id: str, timeout: float = 120) -> list[dict]:
        return self.query(self.named_sql(query_id), timeout)

    def _results(self, qid: str, timeout: float) -> list[dict]:
        deadline = time.monotonic() + timeout
        while True:
            state = self.athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
            if state["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
                break
            if time.monotonic() > deadline:
                raise RuntimeError("query timed out")
            time.sleep(2)
        if state["State"] != "SUCCEEDED":
            raise RuntimeError(f"query {state['State'].lower()}: {state.get('StateChangeReason', '')[:200]}")
        header, rows = None, []
        for page in self.athena.get_paginator("get_query_results").paginate(QueryExecutionId=qid):
            data = page["ResultSet"]["Rows"]
            if header is None:              # the first row of the first page is the column names
                header, data = [c.get("VarCharValue") for c in data[0]["Data"]] if data else [], data[1:]
            rows += [dict(zip(header, [c.get("VarCharValue") for c in r["Data"]])) for r in data]
        return rows

    def curated_objects(self, start: datetime, ids: list[str]) -> list[dict]:
        """The test conversations' curated objects (curated/dt=<day>/<conversation_id>.json)."""
        found, wanted = [], set(ids)
        day = start.date()
        while day <= datetime.now(timezone.utc).date() and wanted:
            for cid in sorted(wanted):
                try:
                    body = self.s3.get_object(Bucket=self.out["lake_bucket"], Key=f"curated/dt={day.isoformat()}/{cid}.json")["Body"]
                except self.s3.exceptions.NoSuchKey:
                    continue
                found.append(json.loads(body.read()))
                wanted.discard(cid)
            day += timedelta(days=1)
        return found


# --------------------------------------------------------------------------- run

def run(spec: dict, sandbox, start: datetime, conversations: dict[str, str], log: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        allowed: Optional[set[str]] = None) -> tuple[bool, list[str]]:
    """conversations: {E7 case ID: Genesys conversation ID} for the chats this run checks."""
    missing = [c for c in spec["chats"] if not conversations.get(c)]
    if missing:
        return False, [f"FAIL no conversation ID for: {', '.join(missing)}", "E5 step 8 FAIL"]
    ids = [conversations[c] for c in spec["chats"]]
    deadline = now() + timedelta(minutes=spec.get("wait_minutes", 10))
    rows, results = [], []
    while True:
        counts = sandbox.ingest(start - timedelta(minutes=2), now())
        rows = sandbox.query(check_sql(sandbox.out["glue_database"], sandbox.out["glue_table"], start, ids))
        results = score(spec["expect"], rows, conversations)
        log(f"[{now():%H:%M:%S}] ingest wrote {counts.get('written', 0)}; {len(rows)}/{len(ids)} test conversations "
            f"in the lake; {sum(ok for _, ok in results)}/{len(results)} expectations met")
        if all(ok for _, ok in results) or now() >= deadline:
            break
        sleep(60)
    lines = [f"{'PASS' if ok else 'FAIL'} {eid}" for eid, ok in results]
    # The shipped named queries, restricted to the test conversations: their grouped results must show them.
    query_rows: dict[str, list[dict]] = {}
    ran_ok = True
    for name, qid in sorted(json.loads(sandbox.out["named_query_ids"]).items()):
        try:
            query_rows[name] = sandbox.query(restrict(sandbox.named_sql(qid), ids))
            lines.append(f"PASS query {name} runs ({len(query_rows[name])} rows for the test conversations)")
        except Exception as exc:  # noqa: BLE001 - reason only
            ran_ok = False
            lines.append(f"FAIL query {name}: {type(exc).__name__}")
    query_results = score_queries(spec.get("queries") or [], query_rows)
    lines += [f"{'PASS' if ok else 'FAIL'} {qid}" for qid, ok in query_results]
    objects = sandbox.curated_objects(start, ids)
    extra = extra_fields(objects, allowed or set())
    lines.append(f"{'PASS' if not extra and objects else 'FAIL'} curated rows hold only schema fields "
                 f"({len(objects)} checked{'; extra: ' + ', '.join(sorted(extra)) if extra else ''})")
    ok = (all(r for _, r in results) and ran_ok and all(r for _, r in query_results)
          and not extra and len(objects) == len(set(ids)))
    lines.append("E5 step 8 pass" if ok else "E5 step 8 FAIL")
    return ok, lines


def chat_command(args: argparse.Namespace, spec: dict) -> list[str]:
    """The messaging_evals.py command for the spec's chats, for the same pack and deployment."""
    return ([sys.executable, str(REPO / "scripts" / "release" / "messaging_evals.py"), "--deployment", args.deployment,
             "--region", args.region, "--genesys-region", args.genesys_region, "--pack", args.pack, "--suite", "e7",
             "--only", ",".join(spec["chats"]), "--parallel", str(len(spec["chats"])),
             "--report-conversations", str(args.conversations)]
            + (["--keep-records"] if args.keep_records else []))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--genesys-region", required=True)
    parser.add_argument("--pack", default="careconnect-health")
    parser.add_argument("--skip-chats", action="store_true",
                        help="don't run chats; check the conversations in --conversations, started since --since minutes ago")
    parser.add_argument("--since", type=int, default=0, help="with --skip-chats: the window starts this many minutes ago")
    parser.add_argument("--conversations", type=Path, default=CONVERSATIONS_FILE,
                        help="{case_id: conversation_id} JSON: written by the chats, read with --skip-chats")
    parser.add_argument("--keep-records", action="store_true",
                        help="keep the EHR records the chats created (passed to messaging_evals.py)")
    args = parser.parse_args(argv)

    import boto3

    session = boto3.session.Session(region_name=args.region)
    spec = load_yaml(REPO / "journey" / args.pack / "evals" / "e5-step8.yaml")
    start = datetime.now(timezone.utc) - timedelta(minutes=args.since if args.skip_chats else 1)
    sandbox = Sandbox(session, args.deployment)
    if not args.skip_chats:
        print(f"running chats: {', '.join(spec['chats'])}", flush=True)
        args.conversations.unlink(missing_ok=True)
        chats = subprocess.run(chat_command(args, spec), capture_output=True, text=True, check=False)
        for line in chats.stdout.splitlines():
            if line.startswith(("PASS", "FAIL", "E7", "records:")):
                print("  chat " + line, flush=True)
        if chats.returncode != EXIT_OK:
            # A harness that couldn't start, or chats that went wrong: the lake can't show the expected outcomes.
            print(f"chat harness exited {chats.returncode}; last lines:", flush=True)
            for line in (chats.stderr or chats.stdout).strip().splitlines()[-5:]:
                print("  " + line[:200])
            print("E5 step 8 FAIL")
            return EXIT_FINDINGS
    if not args.conversations.is_file():
        raise SystemExit(f"no conversation IDs at {args.conversations}: run without --skip-chats first")
    conversations = json.loads(args.conversations.read_text())
    allowed = set(json.loads(SCHEMA_PATH.read_text())["properties"])
    ok, lines = run(spec, sandbox, start, conversations, log=lambda s: print(s, flush=True), allowed=allowed)
    for line in lines:
        print(line)
    return EXIT_OK if ok else EXIT_FINDINGS


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
