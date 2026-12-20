"""The deterministic handoff (investigation/handoff.py): a needs_person chat reaches the review queue even if the AVA doesn't hand off.
Genesys Cloud, SSM and the clock are scripted. Fictional values. Self-contained (E2).
"""
from __future__ import annotations
import json
import pytest
from investigation.conversations import MemoryLinks
from investigation.handoff import Handoff, HandoffSettings, summary
from stack import CONVERSATION, Bridge, Stack

TASK = "tsk_" + "a" * 32
QUEUE = "3d3d3d3d-0000-4000-8000-000000000003"
PARAMETER = "/careconnect/demo/01-front-door/queue_ids"
SETTINGS = HandoffSettings(queue_key="specialists", queue_ids_parameter=PARAMETER, category="review_help", grace_seconds=25)


def participant(pid, purpose, ended=False, attributes=None):
    return {"id": pid, "purpose": purpose, **({"endTime": "2026-12-20T10:00:00Z"} if ended else {}),
            "messages": [{"state": "disconnected" if ended else "connected"}], "attributes": attributes or {}}


class FakeGenesys:
    def __init__(self, participants, fail=None):
        self.participants, self.fail, self.calls = participants, fail, []

    def get(self, path, operation="get"):
        self.calls.append(("GET", path, None))
        return {"participants": self.participants}

    def request(self, method, path, body=None, operation="request"):
        self.calls.append((method, path, body))
        if self.fail == operation:
            raise RuntimeError("scripted")

    def post(self, path, body, operation="post"):
        self.calls.append(("POST", path, body))
        if self.fail == operation:
            raise RuntimeError("scripted")


def make(participants, linked=True, queue_ids=None, fail=None, settings=SETTINGS):
    links = MemoryLinks()
    if linked:
        links.link(CONVERSATION, TASK, 10**10)
    slept = []
    genesys = FakeGenesys(participants, fail)
    read = lambda name: json.dumps({"specialists": QUEUE} if queue_ids is None else queue_ids)  # noqa: E731
    return Handoff(settings, genesys, links, read, sleep=slept.append), genesys, links, slept


AVA_HOLDS_IT = [participant("c1", "customer"), participant("f1", "workflow"), participant("b1", "botflow")]


def test_a_chat_the_ava_holds_gets_the_participant_data_then_moves_to_the_queue_on_the_flows_participant():
    handoff, genesys, _, slept = make(AVA_HOLDS_IT)
    assert handoff.run({"conversation_id": CONVERSATION, "task_id": TASK}) == "transferred"
    assert slept == [25]
    (_, (m1, p1, b1), (m2, p2, b2)) = genesys.calls
    assert (m1, p1) == ("PATCH", f"/api/v2/conversations/{CONVERSATION}/participants/c1/attributes")
    assert b1 == {"attributes": {"careconnect.handoff_route": "specialists", "careconnect.handoff_category": "review_help",
                                 "careconnect.handoff_summary": summary(TASK)}}
    assert (m2, p2, b2) == ("POST", f"/api/v2/conversations/{CONVERSATION}/participants/f1/replace/queue", {"queueId": QUEUE})


def test_the_summary_is_fixed_text_and_the_task_id_only():
    assert summary(TASK).replace(TASK, "T") == "Evidence review T. Open the review panel for the detail."


def test_no_category_in_the_pack_writes_none():
    handoff, genesys, _, _ = make(AVA_HOLDS_IT, settings=HandoffSettings("specialists", PARAMETER))
    handoff.run({"conversation_id": CONVERSATION, "task_id": TASK})
    assert "careconnect.handoff_category" not in genesys.calls[1][2]["attributes"]


@pytest.mark.parametrize("participants,outcome", [
    ([participant("c1", "customer"), participant("f1", "workflow"), participant("a1", "acd")], "with_a_person"),
    ([participant("c1", "customer"), participant("a1", "agent")], "with_a_person"),
    ([participant("c1", "customer", attributes={"careconnect.handoff_route": "specialists"}), participant("f1", "workflow")], "handed_off_by_ava"),
    ([participant("c1", "customer", ended=True), participant("f1", "workflow")], "chat_ended"),
    ([participant("c1", "customer"), participant("b1", "botflow")], "no_flow"),
])
def test_it_changes_nothing_when_a_person_has_it_the_ava_handed_off_or_the_chat_is_over(participants, outcome):
    handoff, genesys, _, _ = make(participants)
    assert handoff.run({"conversation_id": CONVERSATION, "task_id": TASK}) == outcome
    assert [c[0] for c in genesys.calls] == ["GET"]


def test_a_chat_not_linked_to_this_task_is_never_touched():
    handoff, genesys, _, slept = make(AVA_HOLDS_IT, linked=False)
    assert handoff.run({"conversation_id": CONVERSATION, "task_id": TASK}) == "not_linked" and genesys.calls == [] and slept == []
    handoff, genesys, _, _ = make(AVA_HOLDS_IT)
    assert handoff.run({"conversation_id": CONVERSATION, "task_id": "tsk_" + "b" * 32}) == "not_linked" and genesys.calls == []


def test_a_chat_that_ended_during_the_grace_period_is_left_alone():
    handoff, genesys, links, _ = make(AVA_HOLDS_IT)
    handoff.sleep = lambda seconds: links.mark_ended(CONVERSATION)
    assert handoff.run({"conversation_id": CONVERSATION, "task_id": TASK}) == "chat_ended" and genesys.calls == []


@pytest.mark.parametrize("event", [{}, None, {"conversation_id": "not-a-uuid", "task_id": TASK}, {"conversation_id": CONVERSATION, "task_id": "x"}])
def test_a_malformed_event_is_refused(event):
    handoff, genesys, _, _ = make(AVA_HOLDS_IT)
    assert handoff.run(event) == "invalid" and genesys.calls == []


def test_no_queue_and_failures_are_outcomes_never_exceptions():
    handoff, genesys, _, _ = make(AVA_HOLDS_IT, queue_ids={"other": QUEUE})
    assert handoff.run({"conversation_id": CONVERSATION, "task_id": TASK}) == "no_queue" and [c[0] for c in genesys.calls] == ["GET"]
    handoff, _, _, _ = make(AVA_HOLDS_IT, fail="transfer_to_queue")
    assert handoff.run({"conversation_id": CONVERSATION, "task_id": TASK}) == "failed"
    handoff, _, _, _ = make(AVA_HOLDS_IT, settings=HandoffSettings("", PARAMETER))
    assert handoff.run({"conversation_id": CONVERSATION, "task_id": TASK}) == "not_configured"


# ------------------------------------------------------------------ the bridge starts it for every needs_person answer, and only those
def test_the_bridge_starts_the_handoff_for_a_pending_answer_and_not_for_a_final_one():
    s = Stack()
    b = Bridge(s)
    started = []
    b.ctx.handoff = lambda conversation_id, task_id: started.append((conversation_id, task_id))
    pending = b.check()
    assert pending["needs_person"] is True and started == [(CONVERSATION, pending["task_id"])]
    s.accept(pending["task_id"])
    final = b.result(pending["task_id"])
    assert final["needs_person"] is False and len(started) == 1


def test_a_handoff_that_fails_to_start_never_changes_the_answer():
    s = Stack()
    b = Bridge(s)
    expected = Bridge(Stack()).check()
    b.ctx.handoff = lambda conversation_id, task_id: (_ for _ in ()).throw(RuntimeError("lambda down"))
    answer = b.check()
    assert {k: v for k, v in answer.items() if k != "task_id"} == {k: v for k, v in expected.items() if k != "task_id"}
