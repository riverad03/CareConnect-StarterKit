"""The review for a workitem (the panel opens on a workitem in the review queue once the patient has left the chat).
The caller's own Genesys Cloud token decides what they can see; here it is scripted. Fictional IDs. Self-contained (E2).
"""
from __future__ import annotations
import json
import pytest
import review_handler as rh
from careconnect_lib.contracts import validate
from investigation.conversations import GenesysWorkitems, WorkitemFacts
from investigation.review_api import ReviewDenied
from investigation.schemas import schema
from stack import NURSE, NURSE_TOKEN, OTHER_NURSE, OTHER_TOKEN, AGENT_TOKEN
from test_review_panel import Transport, denied, world
WORKITEM = "323e4567-e89b-12d3-a456-426614174000"
WORKTYPE = "423e4567-e89b-12d3-a456-426614174000"
class FakeWorkitems:
    """What Genesys Cloud would say to each caller's own token about one workitem."""
    def __init__(self, facts):
        self.facts_for, self.calls = facts, []
    def facts(self, token, workitem_id):
        self.calls.append((token, workitem_id))
        return self.facts_for if workitem_id == WORKITEM else None
def with_workitem(s, assignee=NURSE, closed=False):
    s.api.workitems = FakeWorkitems(WorkitemFacts(s.task_id, assignee, closed))
    return s
# ------------------------------------------------------------------ the API
def test_the_assignee_with_the_reviewer_role_gets_the_open_review():
    s = with_workitem(world())
    view = s.api.by_workitem(NURSE_TOKEN, WORKITEM)
    validate(schema("review_conversation"), view)
    assert view["task_id"] == s.task_id and view["state"] == "REVIEW_PENDING" and view["review"]["evidence"] and "answer" not in view
    assert s.api.workitems.calls == [(NURSE_TOKEN, WORKITEM)]                       # the caller's own token, not the service's
def test_someone_who_is_not_the_assignee_is_refused_even_with_the_role():
    s = with_workitem(world(), assignee=OTHER_NURSE)
    denied(lambda: s.api.by_workitem(NURSE_TOKEN, WORKITEM), "forbidden")
def test_an_unassigned_workitem_is_refused():
    s = with_workitem(world(), assignee=None)
    denied(lambda: s.api.by_workitem(NURSE_TOKEN, WORKITEM), "forbidden")
def test_the_role_is_checked_before_anything_is_asked_of_genesys_cloud():
    s = with_workitem(world())
    denied(lambda: s.api.by_workitem(AGENT_TOKEN, WORKITEM), "forbidden")           # an agent without the reviewer role
    denied(lambda: s.api.by_workitem("x" * 12, WORKITEM), "unauthenticated")
    assert s.api.workitems.calls == []
def test_a_workitem_the_caller_cannot_see_or_that_is_not_ours_fails_closed():
    s = world()
    s.api.workitems = FakeWorkitems(None)                                           # Genesys Cloud refused, or another worktype, or no task tag
    denied(lambda: s.api.by_workitem(NURSE_TOKEN, WORKITEM), "forbidden")
    s.api.workitems = None                                                          # no way to ask
    denied(lambda: s.api.by_workitem(NURSE_TOKEN, WORKITEM), "forbidden")
def test_a_bad_workitem_id_is_not_found_and_asks_nothing():
    s = with_workitem(world())
    for bad in ("nope", "../x", "", None, 5):
        denied(lambda bad=bad: s.api.by_workitem(NURSE_TOKEN, bad), "not_found")
    assert s.api.workitems.calls == []
def test_a_workitem_whose_task_is_gone_is_not_found():
    s = world()
    s.api.workitems = FakeWorkitems(WorkitemFacts("tsk_" + "Z" * 32, NURSE, False))
    denied(lambda: s.api.by_workitem(NURSE_TOKEN, WORKITEM), "not_found")
def test_after_the_decision_the_person_who_decided_still_gets_the_wording_from_the_closed_workitem():
    s = with_workitem(world())
    s.accept(s.task_id)                                                             # decided by NURSE; resume closes the workitem, which then has no assignee
    s.api.workitems = FakeWorkitems(WorkitemFacts(s.task_id, None, True))
    view = s.api.by_workitem(NURSE_TOKEN, WORKITEM)
    assert view["state"] == "DECIDED" and view["answer"]["message"] and "review" not in view
def test_a_closed_workitem_is_not_open_to_anyone_else():
    s = with_workitem(world())
    s.accept(s.task_id)                                                             # NURSE decided
    s.api.workitems = FakeWorkitems(WorkitemFacts(s.task_id, None, True))
    denied(lambda: s.api.by_workitem(OTHER_TOKEN, WORKITEM), "forbidden")
def test_an_open_but_unassigned_workitem_is_not_open_to_the_person_who_decided_it_earlier():
    s = with_workitem(world())
    s.accept(s.task_id)
    s.api.workitems = FakeWorkitems(WorkitemFacts(s.task_id, None, False))          # not closed: the exception is only for a closed workitem
    denied(lambda: s.api.by_workitem(NURSE_TOKEN, WORKITEM), "forbidden")
def test_the_audit_names_ids_and_outcomes_only():
    s = with_workitem(world())
    s.api.by_workitem(NURSE_TOKEN, WORKITEM)
    entry = s.audit.entries[-1]
    assert entry["action"] == "by_workitem" and entry["outcome"] == "ok" and entry["task_id"] == s.task_id and entry["reviewer_id"] == NURSE
# ------------------------------------------------------------------ over HTTP
def event(path, token=NURSE_TOKEN, method="GET"):
    return {"requestContext": {"http": {"method": method, "path": path}}, "rawPath": path, "headers": {"authorization": f"Bearer {token}"}}
def test_the_route_returns_the_review_and_refuses_the_rest():
    s = with_workitem(world())
    ok = rh.handle(event(f"/reviews/by-workitem/{WORKITEM}"), s.api)
    assert ok["statusCode"] == 200 and json.loads(ok["body"])["task_id"] == s.task_id and ok["headers"]["Cache-Control"] == "no-store"
    assert rh.handle(event(f"/reviews/by-workitem/{WORKITEM}", token=AGENT_TOKEN), s.api)["statusCode"] == 403
    assert rh.handle(event(f"/reviews/by-workitem/{WORKITEM}", token="x" * 12), s.api)["statusCode"] == 401
    assert rh.handle(event("/reviews/by-workitem/not-a-uuid"), s.api)["statusCode"] == 404
    assert rh.handle(event(f"/reviews/by-workitem/{WORKITEM}", method="POST"), s.api)["statusCode"] == 404
    assert rh.handle(event("/reviews/by-workitem/423e4567-e89b-12d3-a456-426614174999"), s.api)["statusCode"] == 403    # not that workitem: same answer as not yours
def test_the_workitem_route_does_not_shadow_the_task_routes():
    s = with_workitem(world())
    assert rh.handle(event(f"/reviews/{s.task_id}"), s.api)["statusCode"] == 200
    assert rh.handle(event("/reviews/by-workitem"), s.api)["statusCode"] == 404
# ------------------------------------------------------------------ the Genesys Cloud lookup (the caller's own token)
def item(**over):
    return {"id": WORKITEM, "externalTag": "tsk_" + "A" * 32, "type": {"id": WORKTYPE}, "assignee": {"id": NURSE}, "statusCategory": "InProgress", **over}
def lookup(transport):
    return GenesysWorkitems("us-west-2", WORKTYPE, transport).facts("tok-tok-tok", WORKITEM)
def test_the_lookup_uses_the_callers_own_token_and_reads_the_tag_assignee_and_state():
    ok = Transport(200, item())
    assert lookup(ok) == WorkitemFacts("tsk_" + "A" * 32, NURSE, False)
    request = ok.requests[0]
    assert request.get_header("Authorization") == "Bearer tok-tok-tok" and request.full_url.endswith(f"/api/v2/taskmanagement/workitems/{WORKITEM}") and request.get_method() == "GET"
    assert lookup(Transport(200, item(statusCategory="Closed", assignee={}))) == WorkitemFacts("tsk_" + "A" * 32, None, True)
def test_the_lookup_fails_closed():
    for bad in (Transport(403, {}), Transport(404, {}), Transport(0), Transport(200), Transport(200, [1]), Transport(200, item(externalTag="not-a-task")),
                Transport(200, item(externalTag=None)), Transport(200, item(type={"id": "923e4567-e89b-12d3-a456-426614174000"})), Transport(200, item(type=None))):
        assert lookup(bad) is None
    ok = Transport(200, item())
    assert GenesysWorkitems("us-west-2", WORKTYPE, ok).facts("", WORKITEM) is None
    assert GenesysWorkitems("us-west-2", WORKTYPE, ok).facts("tok-tok-tok", "../x") is None
    assert GenesysWorkitems("us-west-2", "", ok).facts("tok-tok-tok", WORKITEM) is None             # no worktype configured: nothing is ours
    assert ok.requests == []
    with pytest.raises(ValueError):
        GenesysWorkitems("mars-1", WORKTYPE)
