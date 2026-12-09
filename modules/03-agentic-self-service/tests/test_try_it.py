"""Unit tests for the module 03 driver (handoff.try_it): fake SSM, a fake web messaging guest and a fake Genesys Cloud."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from careconnect_lib.genesys import GenesysError
from handoff import try_it
from handoff.guest import Reply

CONV = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
EARLIER = "9f9f9f9f-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
DEPLOYMENT_ID = "4c5d6e7f-1a2b-4c3d-8e9f-0a1b2c3d4e5f"
FLOW_ID = "7e8f9a0b-1c2d-4e3f-8a9b-0c1d2e3f4a5b"
FRONTDOOR = {"web_deployment_id": DEPLOYMENT_ID, "inbound_flow_id": FLOW_ID}
NOW = datetime(2026, 11, 20, 18, 0, 0, tzinfo=timezone.utc)
LINES = ["Hello", "Sample", "01/02/1990", "I'd like to speak to someone"]   # synthetic
REPLY_TEXT = "Bot reply with private words"
FAKE_ARN = "fake-arn"


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        found = self.values.get(Path.rsplit("/", 1)[-1], {})
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in found.items()]}


class FakeSession:
    def __init__(self, values):
        self.clients = {"ssm": FakeSSM(values)}

    def client(self, name):
        return self.clients[name]


class FakeGuest:
    """Answers the first `answers` lines; records what was said."""
    instances: list["FakeGuest"] = []

    def __init__(self, domain, deployment_id, answers=99):
        self.domain, self.deployment_id, self.answers = domain, deployment_id, answers
        self.replies: list[Reply] = []
        self.said: list[str] = []
        FakeGuest.instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def say(self, text):
        self.said.append(text)
        if len(self.said) <= self.answers:
            self.replies.append(Reply(text=REPLY_TEXT, received_at=0.0))
        return 0.0

    async def wait_for(self, predicate, timeout=30, frames=False, after=0):
        for reply in self.replies[after:]:
            if predicate(reply):
                return reply
        raise TimeoutError("timed out")


class FakeGenesys:
    def __init__(self, step="2", conversations=None):
        self.step = step
        self.conversations = conversations if conversations is not None else [
            {"conversationId": EARLIER, "conversationStart": "2026-11-20T17:55:00.000Z"},
            {"conversationId": CONV, "conversationStart": "2026-11-20T18:00:01.000Z"}]
        self.calls = []

    def post(self, path, body, operation="post"):
        self.calls.append((operation, path, body))
        return {"conversations": self.conversations}

    def get_participant_attributes(self, conversation_id, keys):
        self.calls.append(("attributes", conversation_id, list(keys)))
        return {"careconnect.journey_step": self.step} if self.step else {}


def run(tmp_path, lines, genesys, values=None, answers=99, script=None, **overrides):
    path = tmp_path / "try-script.json"
    path.write_text(json.dumps(LINES) if script is None else script, encoding="utf-8")
    FakeGuest.instances = []
    values = values if values is not None else {"01-front-door": FRONTDOOR,
                                                "12-governance": {"genesys_secret_arn": FAKE_ARN}}
    ns = {"deployment": "try", "region": "test-region", "genesys_region": "us-west-2", "script": str(path), "wait": 1.0,
          "genesys_secret_arn": None}
    ns.update(overrides)
    return try_it.run(argparse.Namespace(**ns), session=FakeSession(values), out=lines.append,
                      guest_factory=lambda d, i: FakeGuest(d, i, answers), genesys=genesys,
                      now=lambda: NOW, sleep=lambda _: None)


def test_sends_every_line_and_reports_the_ava_reached(tmp_path, monkeypatch):
    monkeypatch.setattr(try_it.asyncio, "sleep", _no_sleep)
    lines, org = [], FakeGenesys()
    assert run(tmp_path, lines, org) == 0

    (guest,) = FakeGuest.instances
    assert guest.said == LINES and guest.deployment_id == DEPLOYMENT_ID
    assert lines[1] == f"turns answered: {len(LINES)} of {len(LINES)}"
    assert lines[-1] == f"conversation {CONV}: AVA reached: yes (journey step 2)"   # the earlier conversation is skipped
    assert org.calls[-1] == ("attributes", CONV, ["careconnect.journey_step"])
    query = org.calls[0][2]["segmentFilters"][0]
    assert query["type"] == "and"
    assert {p["dimension"]: p["value"] for p in query["predicates"]} == {
        "mediaType": "message", "messageType": "webmessaging", "flowId": FLOW_ID}
    assert not any("conversations started" in line for line in lines)
    text = "\n".join(lines)
    for value in LINES[1:] + [REPLY_TEXT]:
        assert value not in text


def test_front_door_only_is_not_the_ava(tmp_path, monkeypatch):
    monkeypatch.setattr(try_it.asyncio, "sleep", _no_sleep)
    lines = []
    assert run(tmp_path, lines, FakeGenesys(step="1"), answers=2) == 1
    assert lines[1] == f"turns answered: 2 of {len(LINES)}"
    assert lines[-1].endswith("AVA reached: no (journey step 1)")


def test_conversation_not_in_analytics(tmp_path, monkeypatch):
    monkeypatch.setattr(try_it.asyncio, "sleep", _no_sleep)
    lines = []
    assert run(tmp_path, lines, FakeGenesys(conversations=[])) == 1
    assert "couldn't find the conversation" in lines[-1]


def test_genesys_failure_prints_status_only(tmp_path, monkeypatch):
    monkeypatch.setattr(try_it.asyncio, "sleep", _no_sleep)

    class Down(FakeGenesys):
        def post(self, path, body, operation="post"):
            raise GenesysError(403, operation)

    lines = []
    assert run(tmp_path, lines, Down()) == 1
    assert lines[-1] == "Genesys Cloud query_conversations failed (HTTP 403)"


def test_bad_script_and_missing_outputs(tmp_path):
    lines = []
    assert run(tmp_path, lines, FakeGenesys(), script='{"not": "a list"}') == 1
    assert "--script must be a JSON file" in lines[0] and FakeGuest.instances == []

    lines = []
    assert run(tmp_path, lines, FakeGenesys(), values={}) == 2
    assert "module 01 isn't deployed for try" in lines[0] and "scripts/try.py 03-agentic-self-service" in lines[0]

    lines = []
    assert run(tmp_path, lines, FakeGenesys(), values={"01-front-door": {"web_deployment_id": DEPLOYMENT_ID}}) == 2
    assert "inbound_flow_id" in lines[0]

    lines = []
    assert run(tmp_path, lines, FakeGenesys(), values={"01-front-door": FRONTDOOR}) == 2
    assert "module 12 isn't deployed" in lines[0]


def test_more_than_one_conversation_in_the_flow_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(try_it.asyncio, "sleep", _no_sleep)
    later = "1a1a1a1a-2f4d-4a8b-9c1e-5d6f7a8b9c0d"
    org = FakeGenesys(conversations=[{"conversationId": CONV, "conversationStart": "2026-11-20T18:00:01.000Z"},
                                     {"conversationId": later, "conversationStart": "2026-11-20T18:00:03.000Z"}])
    lines = []
    assert run(tmp_path, lines, org) == 0
    assert any(line.startswith("2 web messaging conversations started") for line in lines)
    assert lines[-1] == f"conversation {CONV}: AVA reached: yes (journey step 2)"


async def _no_sleep(_seconds):
    return None
