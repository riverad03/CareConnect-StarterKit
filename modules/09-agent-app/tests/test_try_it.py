"""Unit tests for the module 09 driver (agent_app.try_it): moto DynamoDB, fake SSM and Genesys Cloud, and a fake
EventBridge that hands each event to the real push function, subscribed to the driver's conversation."""
from __future__ import annotations

import argparse
import copy
import json

from conftest import ASSIST, CONV, TRANSCRIPTS, USER
from careconnect_lib.genesys import GenesysError
from agent_app import push, try_it

QUEUE = "5e1f2a3b-4c5d-4e6f-8a7b-9c0d1e2f3a4b"
FAKE_ARN = "fake-arn"
OUTPUTS = {"feed_insights_bus_name": "careconnect-try-09-insights", "feed_assist_bus_name": "careconnect-try-09-assist",
           "feed_transcript_table_name": TRANSCRIPTS, "feed_assist_table_name": ASSIST, "widget_queue_id": QUEUE,
           "push_function_name": "p"}
GOVERNANCE = {"genesys_secret_arn": FAKE_ARN, "ai_label": "AI-generated."}


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        found = self.values.get(Path.rsplit("/", 1)[-1], {})
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in found.items()]}


class FakeEvents:
    """put_events hands each entry to the real push function, as the rules on the feed buses do."""
    def __init__(self, push_rt):
        self.push_rt = push_rt
        self.entries = []
        self.outcomes = []

    def put_events(self, Entries):  # noqa: N803
        for entry in Entries:
            self.entries.append(copy.deepcopy(entry))
            event = {"source": entry["Source"], "detail-type": entry["DetailType"], "detail": json.loads(entry["Detail"])}
            self.outcomes.append(push.process(event, self.push_rt))
        return {"FailedEntryCount": 0, "Entries": [{"EventId": "e"} for _ in Entries]}


class GenesysOrg:
    """The conversation endpoints the driver uses. The new conversation is CONV; answered after `answer_after` reads."""
    def __init__(self, answer_after=None):
        self.answer_after = answer_after
        self.reads = 0
        self.calls = []
        self.bodies = []
        self.conversation = None

    def post(self, path, body, operation="post"):
        self.calls.append((operation, path))
        self.bodies.append(copy.deepcopy(body))
        self.conversation = {"id": CONV, "participants": [
            {"id": "c", "purpose": "customer"}, {"id": "q", "purpose": "acd", "queueId": body["queueId"]}]}
        return {"conversation": {"id": CONV}}

    def get(self, path, operation="get"):
        self.calls.append((operation, path))
        self.reads += 1
        if self.answer_after is not None and self.reads > self.answer_after and len(self.conversation["participants"]) == 2:
            self.conversation["participants"].append(
                {"id": "a", "purpose": "agent", "callbacks": [{"state": "connected"}]})
        return copy.deepcopy(self.conversation)

    def request(self, method, path, body=None, operation="request"):
        self.calls.append((operation, path))
        for p in self.conversation["participants"]:
            p["endTime"] = "2026-11-20T18:00:00Z"


class FakeSession:
    def __init__(self, values, dynamodb, events):
        self.clients = {"ssm": FakeSSM(values), "dynamodb": dynamodb, "events": events}

    def client(self, name):
        return self.clients[name]


class Clock:
    def __init__(self):
        self.now = 1_790_000_000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def args(**overrides):
    values = {"deployment": "try", "region": "test-region", "genesys_region": "us-west-2", "wait": 30, "poll": 5.0,
              "settle": 1.0, "number": try_it.FICTION_NUMBER, "genesys_secret_arn": None}
    values.update(overrides)
    return argparse.Namespace(**values)


def run(dynamodb, push_rt, org, lines, values=None, **overrides):
    events = FakeEvents(push_rt)
    clock = Clock()
    values = values if values is not None else {"09-agent-app": OUTPUTS, "12-governance": GOVERNANCE}
    code = try_it.run(args(**overrides), session=FakeSession(values, dynamodb, events), out=lines.append,
                      genesys=org, clock=clock, sleep=clock.sleep)
    return code, events


def test_answered_conversation_gets_the_sample_feed_through_the_real_push_function(dynamodb, connections, push_rt, ws):
    connections.opened("conn-1")
    connections.subscribe("conn-1", CONV, USER)   # the app, open next to the driver's conversation
    org, lines = GenesysOrg(answer_after=1), []
    code, events = run(dynamodb, push_rt, org, lines)
    assert code == 0

    assert org.bodies == [{"queueId": QUEUE, "callbackNumbers": [try_it.FICTION_NUMBER], "callbackUserName": "CareConnect try"}]
    assert [e["DetailType"] for e in events.entries] == ["UtteranceAnalyzed"] * 3 + ["AssistSuggested", "CallEnded", "CallSummarized"]
    assert {e["Source"] for e in events.entries if e["EventBusName"] == OUTPUTS["feed_insights_bus_name"]} == {try_it.TRANSCRIPT_SOURCE}
    assert {e["Source"] for e in events.entries if e["EventBusName"] == OUTPUTS["feed_assist_bus_name"]} == {try_it.ASSIST_SOURCE}
    assert events.outcomes == [{"outcome": "sent"}] * 6   # every event found its item and reached the app

    sent = ws.sent["conn-1"]
    assert [m["type"] for m in sent] == ["utterance"] * 3 + ["suggestions", "call_ended", "summary"]
    assert [m["utterance"]["channel"] for m in sent[:3]] == ["patient", "nurse", "patient"]
    assert sent[3]["set"]["ai_label"] == "AI-generated." and sent[5]["summary"]["ai_label"] == "AI-generated."
    assert sent[5]["summary"]["status"] == "ready"
    summarized = json.loads(events.entries[-1]["Detail"])
    assert summarized["ai_generated"] is True

    assert not any(op == "disconnect" for op, _ in org.calls)   # an answered conversation is left alone
    text = "\n".join(lines)
    assert f"conversation {CONV}: an agent is connected" in text
    assert "backlog: 3 utterances, 1 suggestion set, 1 summary written" in text
    assert "events published: UtteranceAnalyzed 3, AssistSuggested 1, CallEnded 1, CallSummarized 1" in text
    for _, sample in try_it.SAMPLE_UTTERANCES:
        assert sample not in text
    for value in (try_it.SAMPLE_SUGGESTION, try_it.SAMPLE_SECTION_TEXT, try_it.FICTION_NUMBER, FAKE_ARN):
        assert value not in text


def test_backlog_is_there_for_an_app_opened_later(dynamodb, readers, push_rt):
    org, lines = GenesysOrg(answer_after=0), []
    code, events = run(dynamodb, push_rt, org, lines)
    assert code == 0 and events.outcomes == [{"outcome": "no_subscribers"}] * 6
    backlog = readers.backlog(CONV)
    assert len(backlog["utterances"]) == 3 and len(backlog["suggestion_sets"]) == 1
    assert backlog["summary"]["status"] == "ready"


def test_nobody_answers_the_conversation_is_disconnected(dynamodb, push_rt):
    org, lines = GenesysOrg(), []
    code, events = run(dynamodb, push_rt, org, lines, wait=12)
    assert code == 1 and events.entries == []
    assert "nobody answered in 12 s" in lines[-2]
    assert lines[-1] == f"conversation {CONV}: disconnected"
    assert ("disconnect", f"/api/v2/conversations/{CONV}/disconnect") in org.calls


def test_genesys_failure_prints_status_only(dynamodb, push_rt):
    class Down(GenesysOrg):
        def post(self, path, body, operation="post"):
            raise GenesysError(403, operation)

    lines = []
    code, _ = run(dynamodb, push_rt, Down(), lines)
    assert code == 1 and lines == ["Genesys Cloud create_conversation failed (HTTP 403)"]


def test_missing_outputs_exit_2(dynamodb, push_rt):
    lines = []
    code, _ = run(dynamodb, push_rt, GenesysOrg(), lines, values={"09-agent-app": {"push_function_name": "p"}})
    assert code == 2
    assert "module 09 isn't deployed for try" in lines[0] and "scripts/try.py 09-agent-app" in lines[0]

    lines = []
    code, _ = run(dynamodb, push_rt, GenesysOrg(), lines, values={"09-agent-app": OUTPUTS})
    assert code == 2 and "module 12 isn't deployed" in lines[0]
