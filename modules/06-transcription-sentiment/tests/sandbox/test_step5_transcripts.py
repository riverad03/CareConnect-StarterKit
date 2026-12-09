"""Sandbox test, step 5 transcripts (evals E5, E12): a real call produces analyzed utterances and CallEnded.

Opt-in. Needs modules 12, 01 (with frontdoor.enable_transcription and the voice
entry) and 06 deployed with the same deployment name, the org transcription
setting on, and call recording on the trunk.

    export CARECONNECT_SANDBOX=1 AWS_REGION=<region>
    pytest tests/sandbox -m sandbox -s

While the test waits (CARECONNECT_CALL_WAIT_MINUTES, default 15): go On Queue
as a Nurse Line member, call the demo number, answer, and as the caller say a
line that names a medication and a symptom (for example "I ran out of my
lisinopril and my ankles are swollen"). Use a short, common drug name:
Comprehend Medical tags "water pill" as a treatment, not a MEDICATION, and
Genesys transcription misheard "hydrochlorothiazide" in the sandbox. Reply as
the nurse, then hang up.

The test checks the latest CallEnded whose conversation has analyzed utterances
(see calls.py), so a call nobody spoke on, or one that ended while the test was
still waiting, doesn't hide the call that was analyzed.

To re-check an earlier call without a new one, set CARECONNECT_CALL_SINCE to the
start of the window (ISO-8601 UTC, for example 2026-11-18T17:30:00Z) and a short
wait (CARECONNECT_CALL_WAIT_MINUTES=1).

Checks: utterances from both channels, at least one MEDICATION entity, a
patient sentiment, one CallEnded, and the analyzer's latency (p95 <= 1 s, E12
part). The latency is the analyzer log's `duration_ms` (handler time per
utterance); the DynamoDB transcript items carry no latency. Prints the
conversation ID, counts, labels and timings only, never text.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.sandbox,
    pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 to run against a sandbox"),
]

from calls import pick_call  # noqa: E402

INFRA = Path(__file__).resolve().parents[2] / "infra"
REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")


def records(logs, group: str, since_ms: int, event: str) -> list[dict]:
    pages = logs.get_paginator("filter_log_events").paginate(
        logGroupName=group, startTime=since_ms, filterPattern=f'{{ $.event = "{event}" }}')
    return [{**json.loads(e["message"][e["message"].index("{"):]), "_ts": e["timestamp"]}
            for page in pages for e in page.get("events", [])]


def test_call_is_analyzed():
    import boto3

    outputs = {k: v["value"] for k, v in json.loads(subprocess.run(
        ["terraform", f"-chdir={INFRA}", "output", "-json"], capture_output=True, text=True, check=True).stdout).items()}
    logs = boto3.client("logs", region_name=REGION)
    group = f"/aws/lambda/{outputs['function_name']}"
    since = os.environ.get("CARECONNECT_CALL_SINCE")
    started_ms = int(datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp() * 1000) if since else int(time.time() * 1000)
    print("\nCall the demo number now, answer as the nurse, speak, then hang up.")

    deadline = time.time() + float(os.environ.get("CARECONNECT_CALL_WAIT_MINUTES", "15")) * 60
    ended, utterances, conv = [], [], None
    while conv is None:
        ended = records(logs, group, started_ms, "call")
        utterances = records(logs, group, started_ms, "utterance") if ended else []
        conv = pick_call(ended, utterances)
        if conv is not None or time.time() >= deadline:
            break
        time.sleep(15)
    assert ended, "no CallEnded: check the org transcription setting, queue transcription and trunk recording"
    assert conv, f"{len(ended)} CallEnded seen, none with analyzed utterances: check queue transcription and the analyzer log"
    print(f"checked conversation {conv} ({len(ended)} CallEnded seen)")
    call = [r for r in ended if r["conversation_id"] == conv][-1]

    analyzed = [r for r in utterances if r.get("conversation_id") == conv and r["outcome"] == "analyzed"]
    channels = {r["channel"] for r in analyzed}
    print(f"utterances analyzed: {len(analyzed)} | channels: {sorted(channels)} | call sentiment: {call.get('call_sentiment')}")
    assert {"patient", "nurse"} <= channels

    db = boto3.client("dynamodb", region_name=REGION)
    items = db.query(TableName=outputs["transcript_table_name"], KeyConditionExpression="pk = :pk",
                     ExpressionAttributeValues={":pk": {"S": f"CALL#{conv}"}})["Items"]
    categories = [e["category"] for i in items if i["sk"]["S"].startswith("UTT#") for e in json.loads(i["entities"]["S"])]
    print("entity categories:", {c: categories.count(c) for c in set(categories)})
    assert "MEDICATION" in categories
    assert any("sentiment" in i for i in items if i.get("channel", {}).get("S") == "patient")

    durations = sorted(r["duration_ms"] for r in analyzed if "duration_ms" in r)
    assert durations, "the analyzer's utterance records carry no duration_ms: latency can't be measured"
    p95 = durations[min(len(durations) - 1, int(len(durations) * 0.95))]
    print(f"analyzer duration: p50 {durations[len(durations) // 2]} ms, p95 {p95} ms")
    assert p95 <= 1000
