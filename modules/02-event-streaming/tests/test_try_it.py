"""Unit tests for the module 02 driver (followup.try_it): moto DynamoDB, fake SSM and Genesys Cloud, and a fake Lambda that runs the real function."""
from __future__ import annotations

import argparse
import copy
import io
import json
import uuid

from conftest import CONFIG, TABLE, FakeGenesys
from careconnect_lib.contracts import errors
from careconnect_lib.genesys import GenesysError
from followup import handler, try_it

FUNCTION = "careconnect-try-02-followup"
QUEUE = "5e1f2a3b-4c5d-4e6f-8a7b-9c0d1e2f3a4b"
AGENT = "3f4a5b6c-7d8e-4f9a-8b1c-2d3e4f5a6b7c"
OUTPUTS = {"followup_function_name": FUNCTION, "try_queue_id": QUEUE, "workbin_id": "w"}


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in self.values.items()]}


class FakeLambda:
    def __init__(self, runtime):
        self.runtime = runtime
        self.events = []

    def get_function_configuration(self, FunctionName):  # noqa: N803
        return {"Environment": {"Variables": {"FOLLOWUP_CONFIG": json.dumps(CONFIG), "FOLLOWUP_TABLE": TABLE}}}

    def invoke(self, FunctionName, Payload):  # noqa: N803
        event = json.loads(Payload)
        self.events.append(event)
        return {"Payload": io.BytesIO(json.dumps(handler.process(event, self.runtime)).encode())}


class GenesysOrg(FakeGenesys):
    """FakeGenesys plus the conversation endpoints the driver uses."""
    def __init__(self, agent_answers=False):
        super().__init__()
        self.conversations: dict[str, dict] = {}
        self.agent_answers = agent_answers
        self.created_bodies = []

    def post(self, path, body, operation="post"):
        if path == "/api/v2/conversations/callbacks":
            self.calls.append((operation, path))
            self.created_bodies.append(copy.deepcopy(body))
            cid = str(uuid.uuid4())
            parts = [{"id": str(uuid.uuid4()), "purpose": "customer"},
                     {"id": str(uuid.uuid4()), "purpose": "acd", "queueId": body["queueId"]}]
            if self.agent_answers:
                parts.append({"id": AGENT, "purpose": "agent"})
            self.conversations[cid] = {"id": cid, "participants": parts}
            return {"conversation": {"id": cid}}
        return super().post(path, body, operation)

    def get(self, path, operation="get"):
        self.calls.append((operation, path))
        return copy.deepcopy(self.conversations.get(path.rsplit("/", 1)[-1], {}))

    def request(self, method, path, body=None, operation="request"):
        self.calls.append((operation, path))
        if path.endswith("/disconnect"):
            for p in self.conversations[path.split("/")[-2]]["participants"]:
                p["endTime"] = "2026-11-20T18:00:00Z"
            return None
        raise AssertionError(path)


class FakeSession:
    def __init__(self, values, dynamodb, lam):
        self.clients = {"ssm": FakeSSM(values), "dynamodb": dynamodb, "lambda": lam}

    def client(self, name):
        return self.clients[name]


def args(**overrides):
    values = {"deployment": "try", "region": "test-region", "conversation_id": None, "wrapup_key": None,
              "number": try_it.FICTION_NUMBER, "genesys_secret_arn": None}
    values.update(overrides)
    return argparse.Namespace(**values)


def run(runtime, dynamodb, genesys, lines, values=OUTPUTS, **overrides):
    runtime.genesys = genesys
    lam = FakeLambda(runtime)
    code = try_it.run(args(**overrides), session=FakeSession(values, dynamodb, lam), out=lines.append, genesys=genesys,
                      clock=lambda: 1_790_000_000.0, sleep=lambda _: None)
    return code, lam


def test_creates_its_own_conversation_replays_the_wrap_up_and_disconnects(runtime, dynamodb):
    org, lines = GenesysOrg(), []
    code, lam = run(runtime, dynamodb, org, lines, wrapup_key="parcel_lost")
    assert code == 0

    assert org.created_bodies == [{"queueId": QUEUE, "callbackNumbers": [try_it.FICTION_NUMBER], "callbackUserName": "CareConnect try"}]
    (cid,) = org.conversations
    (event,) = lam.events
    schema = json.loads((try_it.SCHEMAS / "acw_event.schema.json").read_text())
    assert errors(schema, event) == []
    acd = next(p["id"] for p in org.conversations[cid]["participants"] if p["purpose"] == "acd")
    assert event["conversation_id"] == cid and event["participant_id"] == acd
    assert event["wrapup_code_id"] == next(k for k, v in CONFIG["wrapup_codes"].items() if v["key"] == "parcel_lost")
    assert event["event_time_ms"] == 1_790_000_000_000

    (workitem,) = org.workitems
    # What the driver prints (out). The in-process function's own logs also reach stdout here.
    text = "\n".join(lines)
    assert f"conversation {cid}: created on the stand-in queue" in text
    assert "function: created (wrap-up key parcel_lost" in text
    assert f"workitems: {workitem}" in text
    assert "FollowUpPlanned published: yes" in text
    assert lines[-1] == f"conversation {cid}: disconnected"
    assert ("disconnect", f"/api/v2/conversations/{cid}/disconnect") in org.calls
    for value in ("Alexandra", "pr_SYNTHETIC", "track_parcel", try_it.FICTION_NUMBER, "Trace the parcel"):
        assert value not in text


def test_default_key_is_the_first_with_tasks_and_an_answered_one_is_left_alone(runtime, dynamodb):
    org, lines = GenesysOrg(agent_answers=True), []
    code, lam = run(runtime, dynamodb, org, lines)
    assert code == 0
    assert lam.events[0]["participant_id"] == AGENT   # an agent participant wins
    assert "wrap-up key parcel_damaged" in lines[1]
    assert len(org.workitems) == 2 and "FollowUpPlanned published: no" in lines
    assert lines[-1].endswith("no longer waiting, left as it is")
    assert not any(op == "disconnect" for op, _ in org.calls)


def test_given_conversation_is_used_and_never_disconnected(runtime, dynamodb):
    org, lines = GenesysOrg(), []
    cid = str(uuid.uuid4())
    org.conversations[cid] = {"id": cid, "participants": [{"id": AGENT, "purpose": "agent"}]}
    code, _ = run(runtime, dynamodb, org, lines, values={"followup_function_name": FUNCTION, "try_queue_id": "none"},
                  conversation_id=cid)
    assert code == 0
    assert not any(op in ("create_conversation", "disconnect") for op, _ in org.calls)


def test_no_stand_in_queue_and_no_conversation_is_refused(runtime, dynamodb):
    org, lines = GenesysOrg(), []
    code, lam = run(runtime, dynamodb, org, lines, values={"followup_function_name": FUNCTION, "try_queue_id": "none"})
    assert code == 1 and "pass --conversation-id" in lines[0] and lam.events == [] and org.calls == []


def test_genesys_failure_prints_status_only(runtime, dynamodb):
    class Down(GenesysOrg):
        def post(self, path, body, operation="post"):
            raise GenesysError(403, operation)

    lines = []
    code, _ = run(runtime, dynamodb, Down(), lines)
    assert code == 1 and lines == ["Genesys Cloud create_conversation failed (HTTP 403)"]


def test_missing_outputs_exit_2(runtime, dynamodb):
    lines = []
    code, _ = run(runtime, dynamodb, GenesysOrg(), lines, values={"try_queue_id": QUEUE})
    assert code == 2
    assert "module 02 isn't deployed for try" in lines[0] and "scripts/try.py 02-event-streaming" in lines[0]
