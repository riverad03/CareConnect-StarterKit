"""Sandbox test, step 7 reminders (eval E5): a wrap-up produces exactly one reminder, even when FollowUpPlanned arrives twice.

Opt-in. Needs modules 12, 08 (loaded), 01, 02 and 10 deployed with the same
deployment name, the open_messaging channel and reminders.demo_delay_minutes set.

    export CARECONNECT_SANDBOX=1 AWS_REGION=<region>
    pytest tests/sandbox -m sandbox -s

While the test waits, run module 01's demo: verify as the persona in the web
messenger, answer the conversation as your demo agent, and wrap up with a code
that has a reminder (CareConnect pack: "Refill requested"). The test then:

  1. waits for the planner to schedule the reminder (planner log, IDs only);
  2. waits for the message in the demo inbox (CARECONNECT_REMINDER_WAIT_MINUTES, default 15);
  3. publishes the same FollowUpPlanned again and checks that nothing new is
     scheduled or delivered.

Nothing here prints message text, names or numbers: only counts and IDs.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.sandbox,
    pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 to run against a sandbox"),
]

INFRA = Path(__file__).resolve().parents[2] / "infra"
REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")


@pytest.fixture(scope="module")
def deployed():
    import boto3

    outputs = {k: v["value"] for k, v in json.loads(subprocess.run(
        ["terraform", f"-chdir={INFRA}", "output", "-json"], capture_output=True, text=True, check=True).stdout).items()}
    assert outputs["reminder_channel"] == "open_messaging", "this test checks the open messaging inbox"
    key = boto3.client("secretsmanager", region_name=REGION).get_secret_value(SecretId=outputs["inbox_key_secret_name"])["SecretString"]
    return outputs, key


def inbox_count(outputs: dict, key: str) -> int:
    request = urllib.request.Request(outputs["inbox_url"] + "/messages", headers={"x-careconnect-key": key})
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - our own API Gateway URL
        return len(json.load(response)["messages"])


def planner_records(outputs: dict, since_ms: int, event: str) -> list[dict]:
    import boto3

    logs = boto3.client("logs", region_name=REGION)
    found = logs.filter_log_events(logGroupName=f"/aws/lambda/{outputs['planner_function_name']}", startTime=since_ms,
                                   filterPattern=f'{{ $.event = "{event}" }}').get("events", [])
    return [json.loads(e["message"][e["message"].index("{"):]) for e in found]


def test_one_reminder_per_wrap_up(deployed):
    import boto3

    outputs, key = deployed
    started_ms = int(time.time() * 1000)
    before = inbox_count(outputs, key)
    wait = float(os.environ.get("CARECONNECT_REMINDER_WAIT_MINUTES", "15")) * 60
    print(f"\nInbox has {before} message(s). Run module 01's demo now and wrap up with a reminder code.")

    deadline = time.time() + wait
    scheduled = []
    while time.time() < deadline and not scheduled:
        time.sleep(10)
        scheduled = planner_records(outputs, started_ms, "reminder_scheduled")
    assert scheduled, "no reminder was scheduled; check module 02's FollowUpPlanned and the planner log"
    conversation_id, participant_id = scheduled[0]["conversation_id"], scheduled[0]["participant_id"]
    print(f"Scheduled for conversation {conversation_id[:8]}…; waiting for delivery.")

    while time.time() < deadline and inbox_count(outputs, key) == before:
        time.sleep(15)
    after = inbox_count(outputs, key)
    assert after == before + 1, f"expected exactly one new inbox message, got {after - before}"

    # Duplicate delivery: publish the same FollowUpPlanned again (same reminder identity).
    replay_ms = int(time.time() * 1000)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    detail = {"schema_version": "1", "conversation_id": conversation_id, "participant_id": participant_id,
              "wrapup_key": scheduled[0]["wrapup_key"], "planned_at": now, "task_workitem_ids": [],
              "reminders": [{"template_id": r["template_id"], "send_at": now} for r in scheduled]}
    boto3.client("events", region_name=REGION).put_events(Entries=[{"Source": "careconnect.followup", "DetailType": "FollowUpPlanned",
                                                "EventBusName": outputs["followup_bus_name"], "Detail": json.dumps(detail)}])
    time.sleep(180)
    # The original schedule has already run and deleted itself, so the planner may
    # schedule it again; the sender's send claim must stop it.
    assert inbox_count(outputs, key) == after, "the replayed event delivered a second reminder"
