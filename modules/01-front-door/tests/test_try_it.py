"""Unit tests for the module 01 driver (frontdoor_tools.try_it), with a fake guest and fake SSM. No network."""

from __future__ import annotations

import argparse

from frontdoor_tools import try_it
from frontdoor_tools.guest import Reply

BOT_TEXT = "BOT-REPLY-TEXT-should-never-print"


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in self.values.items()]}


class FakeSession:
    def __init__(self, values):
        self.ssm = FakeSSM(values)

    def client(self, name):
        assert name == "ssm"
        return self.ssm


class FakeGuest:
    """Answers each guest line with a prompt and a quick-reply message, like the bot flow."""

    opened: list[tuple[str, str]] = []
    said: list[str] = []

    def __init__(self, domain, deployment_id, replies=2):
        FakeGuest.opened.append((domain, deployment_id))
        self.replies: list[Reply] = []
        self.count = replies

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def say(self, text):
        FakeGuest.said.append(text)
        if self.count:
            self.replies.append(Reply(text=BOT_TEXT, received_at=0.0))
            self.replies.append(Reply(text=BOT_TEXT, received_at=0.0, quick_replies=["Option"]))
        return 0.0

    async def wait_for(self, predicate, timeout=30, frames=False, after=0):
        for reply in self.replies[after:]:
            if predicate(reply):
                return reply
        raise TimeoutError("timed out")


def args(**overrides):
    values = {"deployment": "try", "region": "test-region", "genesys_region": "us-west-2", "text": "Hello", "wait": 0.1}
    values.update(overrides)
    return argparse.Namespace(**values)


def test_happy_path_counts_replies_and_never_prints_text(capsys, monkeypatch):
    monkeypatch.setattr(try_it.asyncio, "sleep", _no_sleep)
    FakeGuest.opened, FakeGuest.said = [], []
    lines = []
    code = try_it.run(args(), session=FakeSession({"web_deployment_id": "dep-123"}), out=lines.append, guest_factory=FakeGuest)
    assert code == 0
    assert FakeGuest.opened == [(try_it.DOMAINS["us-west-2"], "dep-123")]
    assert FakeGuest.said == ["Hello"]
    text = "\n".join(lines) + capsys.readouterr().out
    assert "bot replies: 2; quick replies: yes" in text
    assert BOT_TEXT not in text and "Option" not in text


def test_no_reply_exits_1(monkeypatch):
    monkeypatch.setattr(try_it.asyncio, "sleep", _no_sleep)
    lines = []
    code = try_it.run(args(), session=FakeSession({"web_deployment_id": "dep-123"}), out=lines.append,
                      guest_factory=lambda d, i: FakeGuest(d, i, replies=0))
    assert code == 1 and lines[-1] == "bot replies: 0; quick replies: no"


def test_session_error_reports_the_type_only():
    class Broken(FakeGuest):
        async def __aenter__(self):
            raise ConnectionRefusedError("detail that isn't printed")

    lines = []
    assert try_it.run(args(), session=FakeSession({"web_deployment_id": "dep-123"}), out=lines.append, guest_factory=Broken) == 1
    assert "ConnectionRefusedError" in lines[-1] and "detail" not in lines[-1]


def test_missing_outputs_exit_2():
    lines = []
    assert try_it.run(args(), session=FakeSession({}), out=lines.append, guest_factory=FakeGuest) == 2
    assert "module 01 isn't deployed for try" in lines[0] and "scripts/try.py 01-front-door" in lines[0]


def test_unknown_genesys_region_is_refused():
    lines = []
    assert try_it.run(args(genesys_region="nowhere-1"), session=FakeSession({}), out=lines.append) == 1
    assert "unknown Genesys Cloud region" in lines[0]


async def _no_sleep(_seconds):
    return None
