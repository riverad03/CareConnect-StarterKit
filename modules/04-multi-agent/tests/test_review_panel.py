"""The review panel's server side: the review for a chat, who may see it, and the workitem that waits for the chat to end.
Fictional text, synthetic IDs. Self-contained (E2).
"""
from __future__ import annotations
import json
import boto3
import pytest
from moto import mock_aws
from careconnect_lib.contracts import validate
import review_handler as rh
import workflow_handlers
from investigation.conversations import DynamoLinks, GenesysConversations, GenesysParticipation, MemoryLinks
from investigation.review_api import ReviewDenied
from investigation.schemas import schema
from investigation.waits import MemoryWaitStore
from investigation.workflow import Workflow
from stack import CONVERSATION, NURSE, NURSE_TOKEN, OTHER_TOKEN, AGENT_TOKEN, Bridge, Stack, script_confirmed, script_nothing
UNKNOWN_TOKEN = "x" * 12
OTHER_CHAT = "223e4567-e89b-12d3-a456-426614174000"
class Escalation:
    def __init__(self):
        self.opened, self.closed = [], []
    def open(self, task, no_evidence=False):
        self.opened.append(task.task_id)
        return "created"
    def close(self, task_id):
        self.closed.append(task_id)
        return "closed"
class Live:
    """A stand-in for GenesysConversations: the IDs of the chats that are still open."""
    def __init__(self, *live):
        self.live = set(live)
    def is_live(self, conversation_id):
        return conversation_id in self.live
def world(live=(CONVERSATION,), script=script_confirmed):
    """A patient asks in CONVERSATION; the workflow runs advance (the bridge starts it) with an escalation recorder."""
    s = Stack()
    s.escalation, s.live = Escalation(), Live(*live)
    s.workflow = Workflow(pipeline=s.pipeline, tasks=s.tasks, reviews=s.reviews, waits=MemoryWaitStore(), engine=s.engine, send_success=lambda t, o: None,
                          clock=lambda: s.now, wait_ttl_seconds=3600, escalation=s.escalation, links=s.links, conversations=s.live)
    b = Bridge(s, script=script, workflow=False)
    answer = b.check()
    from stack import FakeBedrock, governed, FakeAuditLog
    fake = FakeBedrock(script(answer["task_id"]))
    s.runtime_deps.model = governed(fake, FakeAuditLog())
    s.workflow.advance({"task_id": answer["task_id"]})
    s.task_id = answer["task_id"]
    s.participants.allow(NURSE_TOKEN, CONVERSATION)
    return s
def denied(call, code):
    with pytest.raises(ReviewDenied) as error:
        call()
    assert error.value.code == code
# ------------------------------------------------------------------ the review for a chat
def test_the_specialist_on_the_chat_gets_the_open_review():
    s = world()
    view = s.api.by_conversation(NURSE_TOKEN, CONVERSATION)
    validate(schema("review_conversation"), view)
    assert view["task_id"] == s.task_id and view["state"] == "REVIEW_PENDING" and view["ai_label"]
    assert view["review"]["evidence"] and "answer" not in view
def test_the_role_is_checked_on_every_call():
    s = world()
    s.participants.allow(AGENT_TOKEN, CONVERSATION)
    denied(lambda: s.api.by_conversation(AGENT_TOKEN, CONVERSATION), "forbidden")        # an agent without the reviewer role
    denied(lambda: s.api.by_conversation("not-a-token", CONVERSATION), "unauthenticated")
    s.roles.current[NURSE] = frozenset({"Agent"})                                         # the role is revoked: the next call is refused
    denied(lambda: s.api.by_conversation(NURSE_TOKEN, CONVERSATION), "forbidden")
def test_a_reviewer_who_is_not_on_the_conversation_is_refused_and_sees_nothing():
    s = world()
    denied(lambda: s.api.by_conversation(OTHER_TOKEN, CONVERSATION), "forbidden")
    assert s.participants.asked >= 1
    assert s.audit.entries[-1]["outcome"] == "denied"
def test_no_participation_check_means_no_access():
    s = world()
    s.api.participation = None
    denied(lambda: s.api.by_conversation(NURSE_TOKEN, CONVERSATION), "forbidden")
def test_a_conversation_with_no_task_is_not_found_and_a_bad_id_is_not_found():
    s = world()
    s.participants.allow(NURSE_TOKEN, OTHER_CHAT)
    denied(lambda: s.api.by_conversation(NURSE_TOKEN, OTHER_CHAT), "not_found")
    denied(lambda: s.api.by_conversation(NURSE_TOKEN, "../etc"), "not_found")
def test_after_a_decision_the_answer_and_the_fixed_patient_wording_appear():
    s = world()
    s.accept(s.task_id)
    s.pipeline.resume(s.task_id)
    view = s.api.by_conversation(NURSE_TOKEN, CONVERSATION)
    validate(schema("review_conversation"), view)
    assert view["state"] == "DECIDED" and "review" not in view
    assert view["answer"] == {"status": "final", "determination": "not_required", "reason_code": "documented", "message": "Your record already shows it."}
def test_request_information_gives_the_fixed_needs_info_wording():
    s = world()
    s.api.decide(NURSE_TOKEN, s.task_id, {"action": "request_information", "expected_version": s.reviews.get(s.task_id).version})
    s.pipeline.resume(s.task_id)
    view = s.api.by_conversation(NURSE_TOKEN, CONVERSATION)
    assert view["answer"]["status"] == "needs_info" and "approved" not in view["answer"]["message"].lower()
def test_a_task_still_being_investigated_shows_no_review_and_no_answer():
    s = Stack()
    s.participants.allow(NURSE_TOKEN, CONVERSATION)
    task = s.ask(script_confirmed, advance=False).task
    s.links.link(CONVERSATION, task.task_id, 0)
    view = s.api.by_conversation(NURSE_TOKEN, CONVERSATION)
    assert view["state"] == "RECEIVED" or view["state"] == "CHECKED" or "review" not in view
    assert "review" not in view and "answer" not in view
def test_an_already_decided_review_is_refused_a_second_decision():
    s = world()
    s.accept(s.task_id)
    denied(lambda: s.accept(s.task_id, version=1), "wrong_state")                          # the panel shows "already decided"
# ------------------------------------------------------------------ over HTTP
def event(path, token=NURSE_TOKEN, method="GET"):
    return {"requestContext": {"http": {"method": method, "path": path}}, "rawPath": path, "headers": {"authorization": f"Bearer {token}"}}
def test_the_route_returns_the_review_and_refuses_the_rest():
    s = world()
    ok = rh.handle(event(f"/reviews/by-conversation/{CONVERSATION}"), s.api)
    assert ok["statusCode"] == 200 and json.loads(ok["body"])["task_id"] == s.task_id and ok["headers"]["Cache-Control"] == "no-store"
    assert rh.handle(event(f"/reviews/by-conversation/{CONVERSATION}", token=OTHER_TOKEN), s.api)["statusCode"] == 403
    assert rh.handle(event(f"/reviews/by-conversation/{CONVERSATION}", token=AGENT_TOKEN), s.api)["statusCode"] == 403
    assert rh.handle(event(f"/reviews/by-conversation/{CONVERSATION}", token=UNKNOWN_TOKEN), s.api)["statusCode"] == 401
    assert rh.handle(event(f"/reviews/by-conversation/{OTHER_CHAT}"), s.api)["statusCode"] == 403          # not an agent on it: same answer as any chat
    assert rh.handle(event("/reviews/by-conversation/not-a-uuid"), s.api)["statusCode"] == 404
    assert rh.handle(event(f"/reviews/by-conversation/{CONVERSATION}", method="POST"), s.api)["statusCode"] == 404
# ------------------------------------------------------------------ the workitem waits for the chat to end
def test_a_review_in_a_live_chat_has_no_workitem_until_the_chat_ends():
    s = world()
    assert s.escalation.opened == []
    out = s.workflow.chat_ended({"conversation_id": CONVERSATION})
    assert out["outcome"] == "checked" and s.escalation.opened == [s.task_id]
    assert s.links.get(CONVERSATION).ended is True
def ask_again_in_a_new_chat(s):
    """The patient comes back in a new chat and asks about the same review: the bridge links the new chat to the task (conversation_of is now the new one)."""
    s.links.link(OTHER_CHAT, s.task_id, 0)
def test_an_older_chat_ending_while_a_newer_chat_for_the_review_is_live_opens_no_workitem():
    s = world(live=(CONVERSATION, OTHER_CHAT))
    ask_again_in_a_new_chat(s)
    out = s.workflow.chat_ended({"conversation_id": CONVERSATION})
    assert out["outcome"] == "newer_chat_live" and s.escalation.opened == []                # the specialist has the newer chat and the panel
    assert s.links.get(CONVERSATION).ended is True                                          # the older chat is still marked ended
def test_the_newer_chat_ending_opens_the_workitem():
    s = world(live=(CONVERSATION, OTHER_CHAT))
    ask_again_in_a_new_chat(s)
    s.workflow.chat_ended({"conversation_id": CONVERSATION})
    s.live.live.discard(OTHER_CHAT)
    out = s.workflow.chat_ended({"conversation_id": OTHER_CHAT})
    assert out["outcome"] == "checked" and s.escalation.opened == [s.task_id]
def test_an_older_chat_ending_after_the_newer_one_is_over_still_opens_the_workitem():
    s = world(live=(CONVERSATION,))                                                         # the newer chat is not live (ended, or Genesys Cloud can't see it)
    ask_again_in_a_new_chat(s)
    assert s.workflow.chat_ended({"conversation_id": CONVERSATION})["outcome"] == "checked"
    assert s.escalation.opened == [s.task_id]
def test_a_newer_chat_that_is_marked_ended_never_defers_the_older_one():
    s = world(live=(CONVERSATION, OTHER_CHAT))
    ask_again_in_a_new_chat(s)
    s.links.mark_ended(OTHER_CHAT)                                                          # its end event was handled, whatever Genesys Cloud still says
    assert s.workflow.chat_ended({"conversation_id": CONVERSATION})["outcome"] == "checked"
    assert s.escalation.opened == [s.task_id]
def test_the_latest_chat_is_the_one_asked_last_even_if_an_older_chat_asks_again():
    s = world(live=(CONVERSATION, OTHER_CHAT))
    ask_again_in_a_new_chat(s)
    s.links.link(CONVERSATION, s.task_id, 0)                                                # the older chat asks again: it is the latest now
    assert s.links.conversation_of(s.task_id) == CONVERSATION
    assert s.workflow.chat_ended({"conversation_id": OTHER_CHAT})["outcome"] == "newer_chat_live"
    assert s.escalation.opened == []
def test_the_chat_ending_after_a_decision_opens_nothing():
    s = world()
    s.accept(s.task_id)
    s.workflow.chat_ended({"conversation_id": CONVERSATION})
    assert s.escalation.opened == []
def test_an_unlinked_conversation_ending_is_ignored():
    s = world()
    assert s.workflow.chat_ended({"conversation_id": OTHER_CHAT})["outcome"] == "no_review" and s.escalation.opened == []
@pytest.mark.parametrize("event_", [{}, {"conversation_id": "x"}, None, {"conversation_id": 5}])
def test_a_malformed_chat_end_event_is_refused(event_):
    s = world()
    with pytest.raises(ValueError):
        s.workflow.chat_ended(event_)
def test_a_review_with_no_chat_gets_the_workitem_at_once():
    s = world(live=())                                                                     # Genesys Cloud doesn't know the conversation (eval tasks, the harness)
    assert s.escalation.opened == [s.task_id]
def test_a_chat_that_ended_before_the_review_existed_gets_the_workitem_at_once():
    s = Stack()
    s.escalation, s.live = Escalation(), Live(CONVERSATION)
    s.workflow = Workflow(pipeline=s.pipeline, tasks=s.tasks, reviews=s.reviews, waits=MemoryWaitStore(), engine=s.engine, send_success=lambda t, o: None,
                          clock=lambda: s.now, wait_ttl_seconds=3600, escalation=s.escalation, links=s.links, conversations=s.live)
    b = Bridge(s, workflow=False)
    task_id = b.check()["task_id"]
    s.workflow.chat_ended({"conversation_id": CONVERSATION})                                # the patient left while the documents were still being read
    assert s.escalation.opened == []                                                        # no review yet: nothing to open
    from stack import FakeBedrock, governed, FakeAuditLog
    s.runtime_deps.model = governed(FakeBedrock(script_confirmed(task_id)), FakeAuditLog())
    s.workflow.advance({"task_id": task_id})
    assert s.escalation.opened == [task_id]
def test_no_link_store_or_no_liveness_means_the_workitem_opens_at_once():
    s = world()
    s.escalation.opened.clear()
    s.workflow.links = None
    s.workflow._open_workitem(s.task_id)
    assert s.escalation.opened == [s.task_id]
def test_opening_twice_is_one_workitem_by_the_escalations_own_idempotence():
    s = world()
    s.workflow.chat_ended({"conversation_id": CONVERSATION})
    s.workflow.chat_ended({"conversation_id": CONVERSATION})
    assert set(s.escalation.opened) == {s.task_id}
def test_the_lambda_entry_point_hands_the_event_to_the_workflow(monkeypatch):
    s = world()
    monkeypatch.setattr(workflow_handlers, "_built", lambda: type("B", (), {"workflow": s.workflow})())
    assert workflow_handlers.chat_end_handler({"conversation_id": CONVERSATION})["task_id"] == s.task_id
# ------------------------------------------------------------------ the stores and Genesys Cloud lookups
@mock_aws
def test_the_dynamo_links_match_the_memory_links():
    client = boto3.client("dynamodb", region_name="us-east-1")
    client.create_table(TableName="t", AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}],
                        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}], BillingMode="PAY_PER_REQUEST")
    task = "tsk_" + "B" * 32
    for links in (MemoryLinks(), DynamoLinks("t", client)):
        assert links.get(CONVERSATION) is None and links.mark_ended(CONVERSATION) is None and links.conversation_of(task) is None
        links.link(CONVERSATION, task, 1_900_000_000)
        assert links.get(CONVERSATION).task_id == task and links.conversation_of(task) == CONVERSATION and links.get(CONVERSATION).ended is False
        assert links.mark_ended(CONVERSATION).ended is True
        links.link(CONVERSATION, task, 1_900_000_000)                                       # the same task again: the chat stays ended
        assert links.get(CONVERSATION).ended is True
        links.link(CONVERSATION, "tsk_" + "C" * 32, 1_900_000_000)                          # another task in the same chat starts fresh
        assert links.get(CONVERSATION).ended is False
        with pytest.raises(ValueError):
            links.link("nope", task, 1)
class Client:
    def __init__(self, reply=None, error=None):
        self.reply, self.error = reply, error
    def get(self, path, operation="get"):
        if self.error:
            raise self.error
        return self.reply
def test_a_chat_is_live_only_while_the_patients_side_is_open():
    assert GenesysConversations(Client({"participants": [{"purpose": "customer"}, {"purpose": "agent"}]})).is_live(CONVERSATION) is True
    assert GenesysConversations(Client({"participants": [{"purpose": "customer", "endTime": "2026-01-01T00:00:00Z"}]})).is_live(CONVERSATION) is False
    assert GenesysConversations(Client({"participants": []})).is_live(CONVERSATION) is False
    assert GenesysConversations(Client(error=RuntimeError("404"))).is_live(CONVERSATION) is False          # not found, or any failure: don't wait
    assert GenesysConversations(Client({"participants": [{"purpose": "customer"}]})).is_live("nope") is False
class Transport:
    def __init__(self, status=200, body=None):
        self.status, self.body, self.requests = status, body, []
    def __call__(self, request):
        self.requests.append(request)
        return self.status, {}, json.dumps(self.body).encode() if self.body is not None else b""
def test_participation_uses_the_callers_own_token_and_fails_closed():
    ok = Transport(200, {"participants": [{"purpose": "agent", "userId": NURSE}]})
    assert GenesysParticipation("us-west-2", ok).is_agent_on("tok-tok-tok", CONVERSATION, NURSE) is True
    assert ok.requests[0].get_header("Authorization") == "Bearer tok-tok-tok" and CONVERSATION in ok.requests[0].full_url
    other = "99999999-2222-4333-8444-555555555555"
    assert GenesysParticipation("us-west-2", ok).is_agent_on("tok-tok-tok", CONVERSATION, other) is False
    for bad in (Transport(403, {}), Transport(404, {}), Transport(0), Transport(200, {"nope": 1}), Transport(200, [1]), Transport(200)):
        assert GenesysParticipation("us-west-2", bad).is_agent_on("tok-tok-tok", CONVERSATION, NURSE) is False
    assert GenesysParticipation("us-west-2", ok).is_agent_on("", CONVERSATION, NURSE) is False
    assert GenesysParticipation("us-west-2", ok).is_agent_on("tok-tok-tok", "../x", NURSE) is False
    with pytest.raises(ValueError):
        GenesysParticipation("mars-1")
def test_nothing_found_reviews_hand_the_chat_over_too():
    s = world(script=script_nothing)
    assert s.api.by_conversation(NURSE_TOKEN, CONVERSATION)["review"]["notice"] == "no document evidence found"
