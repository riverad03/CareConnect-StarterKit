"""The review API over HTTP: the same guards as ReviewApi, reached through API Gateway's event shape (spec task 5.1)."""
from __future__ import annotations
import json
import pytest
import review_handler as rh
from stack import NURSE, NURSE_TOKEN, OTHER_TOKEN, AGENT_TOKEN, Stack, script_confirmed
def event(method, path, token=NURSE_TOKEN, body=None, headers=None, **extra):
    h = {"authorization": f"Bearer {token}"} if token else {}
    h.update(headers or {})
    return {"requestContext": {"http": {"method": method, "path": path}}, "rawPath": path, "headers": h,
            **({"body": json.dumps(body) if not isinstance(body, str) else body} if body is not None else {}), **extra}
def body(response):
    return json.loads(response["body"])
@pytest.fixture
def s():
    s = Stack()
    s.task_id = s.ask(script_confirmed).task.task_id
    return s
def decision(s, **over):
    return {"action": "accept_value", "value": "true", "rationale": "The note confirms it.", "expected_version": s.reviews.get(s.task_id).version, **over}
def test_list_view_and_decide_round_trip(s):
    listed = rh.handle(event("GET", "/reviews"), s.api)
    assert listed["statusCode"] == 200 and [r["task_id"] for r in body(listed)["reviews"]] == [s.task_id]    # a reviewer needs the ID to open it
    assert "Imaging" not in listed["body"]                                                                 # the list carries no evidence
    viewed = rh.handle(event("GET", f"/reviews/{s.task_id}"), s.api)
    assert viewed["statusCode"] == 200 and body(viewed)["ai_label"]
    decided = rh.handle(event("POST", f"/reviews/{s.task_id}/decision", body=decision(s)), s.api)
    assert decided["statusCode"] == 200 and body(decided)["status"] == "recorded"
    assert s.reviews.get(s.task_id).status == "decided"
def test_responses_are_never_cached():
    s = Stack()
    assert rh.handle(event("GET", "/reviews"), s.api)["headers"]["Cache-Control"] == "no-store"
@pytest.mark.parametrize("headers,token", [({}, None), ({"authorization": "Basic abc"}, None), ({"authorization": "Bearer"}, None),
                                           ({"authorization": "Bearer a b"}, None), ({"authorization": "Bearer " + "x" * 5000}, None)])
def test_a_missing_or_malformed_token_is_401_and_reads_nothing(s, headers, token):
    response = rh.handle(event("GET", f"/reviews/{s.task_id}", token=token, headers=headers), s.api)
    assert response["statusCode"] == 401 and "Imaging" not in response["body"]
def test_a_token_that_is_not_a_reviewer_gets_403_and_no_content(s):
    for t in (AGENT_TOKEN,):
        r = rh.handle(event("GET", f"/reviews/{s.task_id}", token=t), s.api)
        assert r["statusCode"] == 403 and "Imaging" not in r["body"] and "evidence" not in r["body"]
def test_a_second_holder_of_the_role_can_list_view_and_decide(s):
    assert [r["task_id"] for r in body(rh.handle(event("GET", "/reviews", token=OTHER_TOKEN), s.api))["reviews"]] == [s.task_id]
    assert rh.handle(event("GET", f"/reviews/{s.task_id}", token=OTHER_TOKEN), s.api)["statusCode"] == 200
    r = rh.handle(event("POST", f"/reviews/{s.task_id}/decision", token=OTHER_TOKEN, body=decision(s)), s.api)
    assert r["statusCode"] == 200 and s.reviews.get(s.task_id).decided_by != NURSE
@pytest.mark.parametrize("bad", ["not json", "[]", "{}", json.dumps({"action": "accept_value"}), json.dumps({"action": "nope", "expected_version": 1}), "x" * 9000])
def test_a_bad_decision_body_is_400_and_changes_nothing(s, bad):
    r = rh.handle(event("POST", f"/reviews/{s.task_id}/decision", body=bad), s.api)
    assert r["statusCode"] == 400 and s.reviews.get(s.task_id).status == "pending"
def test_a_base64_body_is_refused(s):
    r = rh.handle(event("POST", f"/reviews/{s.task_id}/decision", body=json.dumps(decision(s)), isBase64Encoded=True), s.api)
    assert r["statusCode"] == 400 and s.reviews.get(s.task_id).status == "pending"
def test_a_stale_decision_is_409(s):
    first = rh.handle(event("POST", f"/reviews/{s.task_id}/decision", body=decision(s)), s.api)
    again = rh.handle(event("POST", f"/reviews/{s.task_id}/decision", body=decision(s)), s.api)
    assert first["statusCode"] == 200 and again["statusCode"] in (409, 410)
@pytest.mark.parametrize("method,path", [("GET", "/"), ("GET", "/reviews/nope"), ("DELETE", "/reviews"), ("PUT", "/reviews/tsk_" + "a" * 32),
                                         ("GET", "/reviews/tsk_" + "a" * 32 + "/decision"), ("POST", "/reviews/tsk_" + "a" * 32), ("GET", "/reviews/../x")])
def test_other_routes_are_404(s, method, path):
    assert rh.handle(event(method, path), s.api)["statusCode"] == 404
@pytest.mark.parametrize("bad", [None, "x", [], 5])
def test_a_bad_event_is_400(s, bad):
    assert rh.handle(bad, s.api)["statusCode"] == 400
def test_an_unexpected_failure_is_a_plain_500_with_no_detail(capsys):
    class Broken:
        def list_open(self, token):
            raise RuntimeError("patient Alex Example, born 1980")
    r = rh.handle(event("GET", "/reviews"), Broken())
    assert r["statusCode"] == 500 and body(r) == {"error": "unavailable"}
    assert "Alex" not in r["body"] + capsys.readouterr().out
def test_the_token_never_reaches_a_log(s, capsys):
    rh.handle(event("GET", f"/reviews/{s.task_id}"), s.api)
    rh.handle(event("GET", f"/reviews/{s.task_id}", token=AGENT_TOKEN), s.api)
    assert NURSE_TOKEN not in capsys.readouterr().out and AGENT_TOKEN not in capsys.readouterr().out
def test_a_malformed_task_id_never_reaches_the_api():
    calls = []
    class Spy:
        def view(self, *a): calls.append(a)
        def decide(self, *a): calls.append(a)
    for path in ("/reviews/abc", "/reviews/tsk_short", "/reviews/tsk_" + "a" * 33, "/reviews/' OR 1=1"):
        assert rh.handle(event("GET", path), Spy())["statusCode"] == 404
        assert rh.handle(event("POST", path + "/decision", body="{}"), Spy())["statusCode"] == 404
    assert calls == []
