"""Sandbox test: a real wrap-up creates the care-plan workitems once (eval E5, step 7 task creation).

Opt-in and interactive: after-call work needs a human agent, so the test waits
while you wrap up one conversation in Genesys Cloud.

    export CARECONNECT_SANDBOX=1
    source ../../scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
    pytest tests/sandbox -m sandbox -s

When the test prints "waiting for a wrap-up":
  1. Start a chat on module 01's test page and let it route to a CareConnect queue.
  2. Answer it as your demo agent, end it, and pick a CareConnect wrap-up code
     that creates tasks (for example "Refill requested (<deployment>)").

The test then checks:
  - one workitem per scenario task, in the CareConnect workbin and worktype,
    named from the scenario, due at wrap-up time + due_in_hours (± 2 minutes)
  - the wrap-up record is done, and FollowUpPlanned was published when the
    code has reminders
  - replaying the same event (as a redelivery would) creates nothing new
and finally deletes the workitems it checked. Nothing here prints patient values.

CARECONNECT_WRAPUP_WAIT sets how long to wait (seconds, default 900).
CARECONNECT_USE_EXISTING=1 checks a wrap-up that was already processed (for
example one done after a previous run timed out) instead of waiting for a new one.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.sandbox,
    pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 to run against a sandbox"),
]

INFRA = Path(__file__).resolve().parents[2] / "infra"


@pytest.fixture(scope="module")
def deployed():
    raw = json.loads(subprocess.run(["terraform", f"-chdir={INFRA}", "output", "-json"],
                                    capture_output=True, text=True, check=True).stdout)
    return {k: v["value"] for k, v in raw.items()}


@pytest.fixture(scope="module")
def aws():
    import boto3

    return {"dynamodb": boto3.client("dynamodb"), "lambda": boto3.client("lambda")}


@pytest.fixture(scope="module")
def genesys():
    from careconnect_lib.genesys import GenesysClient

    return GenesysClient(os.environ["GENESYSCLOUD_REGION"], "sandbox-test",
                         credentials=lambda _: (os.environ["GENESYSCLOUD_OAUTHCLIENT_ID"],
                                                os.environ["GENESYSCLOUD_OAUTHCLIENT_SECRET"]))


@pytest.fixture(scope="module")
def function_config(aws, deployed):
    env = aws["lambda"].get_function_configuration(FunctionName=deployed["function_name"])["Environment"]["Variables"]
    return json.loads(env["FOLLOWUP_CONFIG"])


def wrapup_pks(aws, table: str) -> set[str]:
    pks, kwargs = set(), {"TableName": table, "ProjectionExpression": "pk, sk"}
    while True:
        page = aws["dynamodb"].scan(**kwargs)
        pks.update(i["pk"]["S"] for i in page["Items"] if i["sk"]["S"] == "WRAPUP")
        if "LastEvaluatedKey" not in page:
            return pks
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def items_for(aws, table: str, pk: str) -> dict[str, dict]:
    page = aws["dynamodb"].query(TableName=table, KeyConditionExpression="pk = :p",
                                 ExpressionAttributeValues={":p": {"S": pk}}, ConsistentRead=True)
    return {i["sk"]["S"]: i for i in page["Items"]}


def agent_wrapup(genesys, conversation_id: str, participant_id: str) -> tuple[str, int]:
    """The wrap-up code and time Genesys recorded for the agent participant."""
    conversation = genesys.get(f"/api/v2/conversations/{conversation_id}", operation="get_conversation")
    for participant in conversation["participants"]:
        if participant["id"] == participant_id and participant.get("wrapup"):
            ended = participant["wrapup"].get("endTime") or participant.get("endTime")
            moment = datetime.fromisoformat(ended.replace("Z", "+00:00")) if ended else datetime.now(timezone.utc)
            return participant["wrapup"]["code"], int(moment.timestamp() * 1000)
    raise AssertionError("agent participant has no wrap-up")


def test_real_wrapup_creates_workitems_once(deployed, aws, genesys, function_config):
    table = deployed["table_name"]
    codes_with_tasks = {cid: c for cid, c in function_config["wrapup_codes"].items() if c["tasks"]}
    assert codes_with_tasks, "no wrap-up code creates tasks"
    before = set() if os.environ.get("CARECONNECT_USE_EXISTING") == "1" else wrapup_pks(aws, table)
    wait = int(os.environ.get("CARECONNECT_WRAPUP_WAIT", "900"))
    print(f"\nwaiting for a wrap-up (up to {wait}s). Use one of: "
          + ", ".join(sorted(c["key"] for c in codes_with_tasks.values())), flush=True)

    deadline, new = time.time() + wait, None
    while time.time() < deadline and new is None:
        fresh = wrapup_pks(aws, table) - before
        for pk in fresh:
            if items_for(aws, table, pk).get("WRAPUP", {}).get("status", {}).get("S") == "done":
                new = pk
        if new is None:
            time.sleep(5)
    assert new, "no processed wrap-up arrived in time (check the code has tasks, and the function's logs)"

    _, conversation_id, participant_id = new.split("#")
    code_id, wrapped_ms = agent_wrapup(genesys, conversation_id, participant_id)
    entry = function_config["wrapup_codes"].get(code_id)
    assert entry is not None, "the wrap-up used isn't a CareConnect code with follow-up work"
    items = items_for(aws, table, new)
    task_items = {sk.split("#", 1)[1]: i for sk, i in items.items() if sk.startswith("TASK#")}
    assert set(task_items) == {t["id"] for t in entry["tasks"]}

    workitem_ids = []
    try:
        for task in entry["tasks"]:
            workitem_id = task_items[task["id"]]["workitem_id"]["S"]
            workitem_ids.append(workitem_id)
            workitem = genesys.get(f"/api/v2/taskmanagement/workitems/{workitem_id}", operation="get_workitem")
            assert workitem["name"] == task["title"]
            assert workitem["type"]["id"] == deployed["worktype_id"]
            assert workitem["workbin"]["id"] == deployed["workbin_id"]
            assert conversation_id in workitem["description"]
            due = datetime.fromisoformat(workitem["dateDue"].replace("Z", "+00:00"))
            expected = datetime.fromtimestamp(wrapped_ms / 1000, tz=timezone.utc) + timedelta(hours=task["due_in_hours"])
            assert abs((due - expected).total_seconds()) < 120

        assert ("published_at" in items["WRAPUP"]) == bool(entry["reminders"])

        # Redelivery: the same wrap-up again, as EventBridge would send it.
        replay = {"event_id": str(uuid.uuid4()), "conversation_id": conversation_id, "participant_id": participant_id,
                  "wrapup_code_id": code_id, "event_time_ms": wrapped_ms}
        response = aws["lambda"].invoke(FunctionName=deployed["function_name"], Payload=json.dumps(replay).encode())
        result = json.loads(response["Payload"].read())
        assert result["outcome"] == "duplicate"
        for task in entry["tasks"]:
            tag_query = {"filters": [
                {"name": "typeId", "type": "String", "operator": "EQ", "values": [deployed["worktype_id"]]},
                {"name": "externalTag", "type": "String", "operator": "EQ",
                 "values": [genesys.get(f"/api/v2/taskmanagement/workitems/{task_items[task['id']]['workitem_id']['S']}",
                                        operation="get_workitem")["externalTag"]]},
            ], "pageSize": 5}
            found = genesys.post("/api/v2/taskmanagement/workitems/query", tag_query, operation="query_workitems")
            assert len(found["entities"]) == 1, "the external-tag query should find exactly the one workitem"
    finally:
        for workitem_id in workitem_ids:
            genesys.request("DELETE", f"/api/v2/taskmanagement/workitems/{workitem_id}", operation="delete_workitem")
