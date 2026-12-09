"""Sandbox test, step 5 assist (evals E5, E12): a real call gets grounded suggestions and a draft summary.

Opt-in. Needs modules 12, 01 (voice entry, transcription on), 06 and 07
deployed with the same deployment name, the org transcription setting on, and
call recording on the trunk.

    export CARECONNECT_SANDBOX=1 AWS_REGION=<region>
    pytest tests/sandbox -m sandbox -s

While the test waits (CARECONNECT_CALL_WAIT_MINUTES, default 15): go On Queue
as a Nurse Line member, call the demo number and answer. As the caller say a
line that names a medication and a symptom (for example "I ran out of my
lisinopril and my ankles are swollen"), wait a few seconds, reply as the nurse,
then hang up.

Checks: at least one AssistSuggested with a source document during the call,
one CallSummarized with status ready after hang-up, the stored items are
labeled AI-generated, and E12: from the utterance arriving in AWS (module 06)
to AssistSuggested (module 07), p95 <= 3 s. Prints counts, IDs and timings
only, never text.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.sandbox,
    pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 to run against a sandbox"),
]

INFRA = Path(__file__).resolve().parents[2] / "infra"
REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
E12_P95_MS = 3000


def records(logs, group: str, since_ms: int, event: str) -> list[dict]:
    """Log records for one event name, each with its CloudWatch timestamp (ms) as _ts."""
    pages = logs.get_paginator("filter_log_events").paginate(
        logGroupName=group, startTime=since_ms, filterPattern=f'{{ $.event = "{event}" }}')
    found = []
    for page in pages:
        for e in page.get("events", []):
            r = json.loads(e["message"][e["message"].index("{"):])
            r["_ts"] = e["timestamp"]
            found.append(r)
    return found


def test_call_gets_suggestions_and_a_summary():
    import boto3

    outputs = {k: v["value"] for k, v in json.loads(subprocess.run(
        ["terraform", f"-chdir={INFRA}", "output", "-json"], capture_output=True, text=True, check=True).stdout).items()}
    deployment = outputs["assist_bus_name"].removeprefix("careconnect-").removesuffix("-07-assist")
    logs = boto3.client("logs", region_name=REGION)
    suggest_group = f"/aws/lambda/{outputs['suggest_function_name']}"
    summarize_group = f"/aws/lambda/{outputs['summarize_function_name']}"
    analyzer_group = f"/aws/lambda/careconnect-{deployment}-06-analyzer"
    started_ms = int(time.time() * 1000)

    print("\nCall the demo number now, answer as the nurse, speak, then hang up.")
    deadline = time.time() + float(os.environ.get("CARECONNECT_CALL_WAIT_MINUTES", "15")) * 60
    summaries = []
    while time.time() < deadline and not summaries:
        time.sleep(15)
        summaries = [r for r in records(logs, summarize_group, started_ms, "summarize") if r["outcome"] in ("ready", "unavailable")]
    assert summaries, "no CallSummarized: check module 06's CallEnded, the summary queue and its dead-letter queue"
    conv = summaries[-1]["conversation_id"]
    print(f"summary: {summaries[-1]['outcome']} | guardrail {summaries[-1].get('guardrail')} | sections {summaries[-1].get('sections')}")
    assert summaries[-1]["outcome"] == "ready"

    attempts = [r for r in records(logs, suggest_group, started_ms, "suggest") if r.get("conversation_id") == conv]
    outcomes = {}
    for r in attempts:
        outcomes[r["outcome"]] = outcomes.get(r["outcome"], 0) + 1
    print("suggest outcomes:", outcomes)
    suggested = [r for r in attempts if r["outcome"] == "suggested"]
    assert suggested, "no grounded suggestion: see the outcomes above (no_grounding means min_relevance may be too high)"
    print("source documents:", sorted({d for r in suggested for d in (r.get("source_doc_ids") or "").split(",") if d}))
    assert all(r.get("source_doc_ids") for r in suggested)

    db = boto3.client("dynamodb", region_name=REGION)
    items = db.query(TableName=outputs["assist_table_name"], KeyConditionExpression="pk = :pk",
                     ExpressionAttributeValues={":pk": {"S": f"CALL#{conv}"}})["Items"]
    sets = [i for i in items if i["sk"]["S"].startswith("SUG#")]
    summary = next(i for i in items if i["sk"]["S"] == "SUM")
    assert sets and all(i["ai_label"]["S"] for i in sets) and summary["ai_label"]["S"]
    assert all(s["sources"] for i in sets for s in json.loads(i["suggestions"]["S"]))
    print(f"stored: {len(sets)} suggestion set(s), summary status {summary['status']['S']}")

    # E12: utterance in AWS (module 06's log time minus its processing time) -> AssistSuggested (module 07's log time).
    arrivals = {r["utterance_id"]: r["_ts"] - int(r.get("duration_ms", 0))
                for r in records(logs, analyzer_group, started_ms, "utterance") if r.get("conversation_id") == conv}
    latencies = sorted(r["_ts"] - arrivals[r["utterance_id"]] for r in suggested if r.get("utterance_id") in arrivals)
    assert latencies, "couldn't match suggestions to module 06's utterance records"
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]
    print(f"E12 utterance -> AssistSuggested: p50 {latencies[len(latencies) // 2]} ms, p95 {p95} ms (n={len(latencies)})")
    assert p95 <= E12_P95_MS
