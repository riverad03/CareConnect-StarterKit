"""Tests for scripts/release/_queues.py (finding 6: harnesses clean up their chats). No network."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "release"))
import _queues as q  # noqa: E402

QUEUES = {"queue-nurse", "queue-services"}


def conv(*participants):
    return {"participants": list(participants)}


CUSTOMER = {"purpose": "customer"}
ACD = {"purpose": "acd", "queueId": "queue-nurse"}


def test_waiting_in_a_deployment_queue():
    assert q.waiting_in(conv(CUSTOMER, ACD), QUEUES)


def test_agent_connected_is_not_waiting():
    assert not q.waiting_in(conv(CUSTOMER, ACD, {"purpose": "agent"}), QUEUES)
    # an agent who already left doesn't count
    assert q.waiting_in(conv(CUSTOMER, ACD, {"purpose": "agent", "endTime": "t"}), QUEUES)


def test_other_queue_is_not_waiting():
    assert not q.waiting_in(conv(CUSTOMER, {"purpose": "acd", "queueId": "someone-elses"}), QUEUES)
    assert not q.waiting_in(conv(CUSTOMER, {"purpose": "workflow"}), QUEUES)   # still in a bot flow


def test_left_our_queue_is_not_waiting():
    # Passed through the Nurse Line, now waits in someone else's queue (or is back in a flow).
    ended_acd = {"purpose": "acd", "queueId": "queue-nurse", "endTime": "t"}
    assert not q.waiting_in(conv(CUSTOMER, ended_acd, {"purpose": "acd", "queueId": "someone-elses"}), QUEUES)
    assert not q.waiting_in(conv(CUSTOMER, ended_acd, {"purpose": "agent", "endTime": "t"}), QUEUES)


def test_ended_is_not_waiting():
    assert not q.waiting_in(conv({"purpose": "customer", "endTime": "t"}, ACD), QUEUES)


class FakeApi:
    def __init__(self, conversations):
        self.conversations = conversations
        self.posts = []

    def __call__(self, method, path, body=None):
        cid = path.split("/")[4]
        if method == "GET":
            return self.conversations[cid]
        self.posts.append(cid)
        return {}


def test_disconnect_posts_only_for_waiting_conversations():
    api = FakeApi({
        "waiting": conv(CUSTOMER, ACD),
        "agent": conv(CUSTOMER, ACD, {"purpose": "agent"}),
        "bot": conv(CUSTOMER, {"purpose": "workflow"}),
    })
    out = q.disconnect(api, ["waiting", "agent", "bot", "waiting", ""], QUEUES)
    assert api.posts == ["waiting"]
    assert out == [("waiting", "disconnected"), ("agent", "skipped_agent"), ("bot", "skipped_not_waiting")]


def test_disconnect_without_apply_only_lists():
    api = FakeApi({"waiting": conv(CUSTOMER, ACD)})
    assert q.disconnect(api, ["waiting"], QUEUES, apply=False) == [("waiting", "would_disconnect")]
    assert api.posts == []
