"""The version 2 check and re-entry (spec 04-evidence-investigation, tasks 4.6 to 4.8; T01 to T04, T14, R11 to R13).
What the AVA is told, round trip by round trip, and what the bridge must not do: decide while pending, promise anything,
offer a case it can't stand behind, touch another patient's task, or change what happens outside the investigation's scope.
Fictional text. Self-contained (E2).
"""
from __future__ import annotations
import base64
import json
import re
import pytest
from careconnect_lib.contracts import InvalidInput, validate
from investigation import bridge_v2
from investigation.responses import validate_response
from investigation.routes import CHECK_ROUTE, RESULT_ROUTE, dispatch
from investigation.schemas import schema
from investigation.settings import Settings
from bridge import handler as bridge
from stack import (CONVERSATION, NURSE_TOKEN, PATIENT_REF, PENDING_WORDS, Bridge, Stack, ehr_fact, script_confirmed, script_negative, script_nothing)
PROMISES = re.compile(r"\b(approved|covered|covers|paid|pays?|payment|medically necessary|guarantee[sd]?|call ?back|call you|contact you|follow(ing)? up|"
                      r"within|shortly|soon|minutes?|hours?|days?)\b", re.IGNORECASE)
def checked(response):
    """Every answer follows the version 2 contract and its status rules."""
    validate(schema("investigation_response"), response)
    return validate_response(response)
# ------------------------------------------------------------------ T14: pending, then final
def test_T14_a_missing_fact_gives_the_pending_answer_and_nothing_else():
    s = Stack()
    b = Bridge(s)
    response = checked(b.check())
    assert response == {"version": 2, "status": "pending_review", "message_id": "hold_for_specialist", "message": PENDING_WORDS["hold_for_specialist"],
                        "task_id": response["task_id"], "case_offer": False, "needs_person": True}      # every open review hands the chat to a person
    assert not {"determination", "reason_code", "explanation"} & set(response)         # no decision fields while pending
    assert b.records == [] and s.counters["specialist_calls"] == 0                       # no case recorded, nothing sent to the rules
    assert not PROMISES.search(response["message"])
def test_T14_the_same_patient_asking_again_while_pending_gets_the_same_task_and_no_second_workflow():
    s = Stack()
    b = Bridge(s)
    first, second = checked(b.check()), checked(b.check())
    assert first == second and len(b.started) == 1 and len(s.tasks.events(first["task_id"])) == 7
def test_T14_after_a_person_accepts_the_patient_gets_the_final_fixed_wording():
    s = Stack()
    b = Bridge(s)
    task_id = b.check()["task_id"]
    s.accept(task_id)
    for answer in (b.result(task_id), b.check()):                                       # by task ID, and by asking the same question again
        checked(answer)
        assert answer == {"version": 2, "status": "final", "determination": "not_required", "reason_code": "documented",
                          "message": "Your record already shows it.", "task_id": task_id, "case_offer": False, "needs_person": False}
    assert b.records == []                                                              # not_required: no case can follow, so nothing recorded
def test_T14_a_final_answer_with_a_case_offers_one_only_because_module_08_recorded_the_check():
    s = Stack()
    b = Bridge(s, script=script_negative)
    task_id = b.check()["task_id"]
    s.accept(task_id, value="false", rationale="Corrected note says it is not shown.")
    answer = checked(b.result(task_id))
    assert (answer["determination"], answer["case_offer"], answer["message"]) == ("required", True, "Needs approval first.")
    assert b.records == [(PATIENT_REF, "scan", "required")]
@pytest.mark.parametrize("record_result", [False, RuntimeError("module 08 is down")], ids=["refused", "raised"])
def test_T14_if_the_check_cannot_be_recorded_the_answer_stands_and_no_case_is_offered(record_result):
    s = Stack()
    b = Bridge(s, script=script_negative, record_result=record_result)
    task_id = b.check()["task_id"]
    s.accept(task_id, value="false", rationale="Corrected note says it is not shown.")
    answer = checked(b.result(task_id))
    assert answer["determination"] == "required" and answer["case_offer"] is False
def test_T14_no_answer_anywhere_promises_approval_payment_a_call_or_a_time():
    s = Stack()
    b = Bridge(s, script=script_negative)
    answers = [b.check()]
    task_id = answers[0]["task_id"]
    s.accept(task_id, value="false", rationale="Corrected note says it is not shown.")
    answers += [b.result(task_id), b.check()]
    for answer in answers:
        assert not PROMISES.search(json.dumps({k: v for k, v in answer.items() if k == "message"})), answer
# ------------------------------------------------------------------ T01 to T03: out of scope, and the fast path
def test_T02_out_of_scope_plans_keep_the_existing_check_and_touch_nothing_new():
    s = Stack()
    b = Bridge(s, plan="plan_a", status="unknown")
    answer = checked(b.check())
    assert answer == {"version": 2, "status": "final", "determination": "required", "reason_code": "legacy_check",
                      "message": "AI-generated: Needs approval first.", "case_offer": True, "needs_person": False}
    assert b.counters["legacy"] == 1 and b.started == [] and s.counters["specialist_calls"] == 0     # the existing check ran; no new path did
    assert s.tasks._tasks == {} and b.records == []                                                  # no task, and the bridge recorded nothing itself
@pytest.mark.parametrize("status,determination,reason,records", [("true", "not_required", "documented", []),
                                                                  ("false", "required", "review", [(PATIENT_REF, "scan", "required")])])
def test_T03_verified_facts_decide_with_no_task_no_search_no_review(status, determination, reason, records):
    s = Stack()
    b = Bridge(s, status=status)
    answer = checked(b.check())
    assert (answer["status"], answer["determination"], answer["reason_code"], "task_id" in answer) == ("final", determination, reason, False)
    assert s.tasks._tasks == {} and b.started == [] and b.records == records
    assert s.specialist_requests == [{"procedure_id": "scan", "plan_id": "plan_b", "facts": [{"id": "fact_one", "present": status == "true"}]}]
    assert s.reviews.get("tsk_" + "A" * 32) is None
def test_a_stale_verified_fact_is_set_aside_and_investigated():
    s = Stack()
    b = Bridge(s, status=[ehr_fact("true", as_of="2019-01-01")])
    assert checked(b.check())["status"] == "pending_review" and s.counters["specialist_calls"] == 0
def test_conflicting_structured_facts_wait_for_a_person_and_no_model_searches():
    s = Stack()
    b = Bridge(s, status="conflicting", script=None)
    answer = checked(b.check())
    assert answer["status"] == "pending_review" and s.investigator.requests == [] and s.counters["specialist_calls"] == 0
def test_an_unknown_procedure_is_not_found_before_anything_is_read():
    s = Stack()
    b = Bridge(s)
    assert checked(b.check("no_such_procedure")) == {"version": 2, "status": "not_found", "reason_code": "unknown_procedure", "case_offer": False, "needs_person": False}
    assert b.counters["coverage"] == 0
def test_no_coverage_is_not_found_with_the_reason():
    b = Bridge(Stack(), plan=None)
    assert checked(b.check()) == {"version": 2, "status": "not_found", "reason_code": "session_not_found", "case_offer": False, "needs_person": False}
def test_a_specialist_that_fails_is_unavailable_and_no_case_is_offered():
    s = Stack(specialist=lambda request: (_ for _ in ()).throw(TimeoutError("down")))
    b = Bridge(s, status="true")
    assert checked(b.check()) == {"version": 2, "status": "unavailable", "reason_code": "agent_unavailable", "case_offer": False, "needs_person": False}
    assert b.records == []
def test_a_version_1_shaped_fact_list_is_unavailable_never_read_as_no():
    b = Bridge(Stack(), status=[{"id": "fact_one", "present": False}])
    assert checked(b.check())["reason_code"] == "facts_invalid" and b.stack.tasks._tasks == {}
# ------------------------------------------------------------------ 4.7 re-entry: the handle alone is nothing
def test_re_entry_returns_pending_then_the_stored_answer():
    s = Stack()
    b = Bridge(s)
    task_id = b.check()["task_id"]
    assert checked(b.result(task_id))["status"] == "pending_review"
    s.accept(task_id)
    assert checked(b.result(task_id))["status"] == "final"
def test_re_entry_for_another_patients_task_is_not_found_exactly_like_a_task_that_does_not_exist():
    s = Stack()
    mine = Bridge(s)
    task_id = mine.check()["task_id"]
    theirs = Bridge(s, subject="sk_" + "fedcba9876543210" * 2)             # a different verified patient
    stranger, nothing = checked(theirs.result(task_id)), checked(theirs.result("tsk_" + "Z" * 32))
    assert stranger == nothing == {"version": 2, "status": "not_found", "reason_code": "task_not_found", "case_offer": False, "needs_person": False}
    assert task_id not in json.dumps(stranger)
def test_re_entry_needs_a_verified_session():
    s = Stack()
    b = Bridge(s)
    task_id = b.check()["task_id"]
    b.plan = None                                                            # the patient reference has expired
    assert checked(b.result(task_id))["status"] == "not_found"
@pytest.mark.parametrize("request_", [{}, {"patient_ref": PATIENT_REF, "task_id": "demo-task-01", "conversation_id": CONVERSATION},
                                      {"patient_ref": "bad", "task_id": "tsk_" + "A" * 32, "conversation_id": CONVERSATION},
                                      {"patient_ref": PATIENT_REF, "task_id": "tsk_" + "A" * 32}])
def test_a_malformed_re_entry_request_is_refused(request_):
    b = Bridge(Stack())
    with pytest.raises(InvalidInput):
        bridge_v2.result_v2(request_, b.ctx)
    assert b.counters["coverage"] == 0
@pytest.mark.parametrize("request_", [{}, {"patient_ref": PATIENT_REF, "procedure_id": "scan"}, {"patient_ref": PATIENT_REF, "procedure_id": "scan", "conversation_id": CONVERSATION, "criterion_id": "x"}])
def test_a_malformed_check_request_is_refused(request_):
    b = Bridge(Stack())
    with pytest.raises(InvalidInput):
        bridge_v2.check_v2(request_, b.ctx)
    assert b.counters["coverage"] == 0
# ------------------------------------------------------------------ 4.8 the case guard
@pytest.mark.parametrize("action,status", [("reject_candidate", "unresolved"), ("defer", "unresolved"), ("request_information", "needs_info")])
def test_a_rejected_deferred_or_information_requested_question_never_offers_or_records_a_case(action, status):
    s = Stack()
    b = Bridge(s)
    task_id = b.check()["task_id"]
    s.api.decide(NURSE_TOKEN, task_id, {"action": action, "expected_version": 1})
    answer = checked(b.result(task_id))
    assert answer["status"] == status and answer["case_offer"] is False and "determination" not in answer
    assert answer["message"] == PENDING_WORDS[status] and b.records == [] and s.counters["specialist_calls"] == 0
def test_nothing_found_waits_for_a_person_asks_for_one_and_offers_no_case():
    s = Stack()
    b = Bridge(s, script=script_nothing)
    first = checked(b.check())
    task_id = first["task_id"]
    answer = checked(b.result(task_id))
    assert answer["status"] == "pending_review" and answer["case_offer"] is False and b.records == []
    assert first["needs_person"] is True and answer["needs_person"] is True            # a review for an unknown result
    assert answer["message"] == PENDING_WORDS["hold_for_specialist"]                   # the fixed hold wording
def test_a_review_with_evidence_asks_for_a_person_too_on_the_first_answer_and_later():
    s = Stack()
    b = Bridge(s)
    first = checked(b.check())
    assert first["needs_person"] is True and first["message_id"] == "hold_for_specialist"
    assert checked(b.result(first["task_id"]))["needs_person"] is True
def test_without_hold_wording_in_the_pack_the_pending_message_is_used():
    s = Stack()
    b = Bridge(s)
    b.ctx.messages = {k: v for k, v in PENDING_WORDS.items() if k != "hold_for_specialist"}
    answer = checked(b.check())
    assert answer["message_id"] == "pending_review" and answer["needs_person"] is True
def test_the_chat_is_linked_to_the_task_for_a_new_task_and_for_an_existing_one():
    s = Stack()
    b = Bridge(s)
    first = b.check()
    assert s.links.get(CONVERSATION).task_id == first["task_id"] and s.links.conversation_of(first["task_id"]) == CONVERSATION
    other = "223e4567-e89b-12d3-a456-426614174000"
    from investigation.bridge_v2 import check_v2, result_v2
    again = check_v2({"patient_ref": PATIENT_REF, "procedure_id": "scan", "conversation_id": other}, b.ctx)
    assert again["task_id"] == first["task_id"] and s.links.get(other).task_id == first["task_id"]
    third = "323e4567-e89b-12d3-a456-426614174000"
    result_v2({"patient_ref": PATIENT_REF, "task_id": first["task_id"], "conversation_id": third}, b.ctx)
    assert s.links.get(third).task_id == first["task_id"]
def test_a_link_that_cannot_be_written_never_blocks_the_answer():
    s = Stack()
    b = Bridge(s)
    class Broken:
        def link(self, *a):
            raise RuntimeError("nope")
    b.ctx.links = Broken()
    assert checked(b.check())["status"] == "pending_review"
def test_a_nurse_rejecting_an_unknown_review_leaves_the_patient_with_a_person():
    s = Stack()
    b = Bridge(s, script=script_nothing)
    task_id = b.check()["task_id"]
    s.api.decide(NURSE_TOKEN, task_id, {"action": "reject_candidate", "expected_version": 1})
    answer = checked(b.result(task_id))
    assert answer["status"] == "unresolved" and answer["needs_person"] is True
def test_asking_for_more_information_does_not_ask_for_a_person():
    s = Stack()
    b = Bridge(s, script=script_nothing)
    task_id = b.check()["task_id"]
    s.api.decide(NURSE_TOKEN, task_id, {"action": "request_information", "expected_version": 1})
    answer = checked(b.result(task_id))
    assert answer["status"] == "needs_info" and answer["needs_person"] is False
def test_an_expired_task_asks_for_a_person():
    s = Stack()
    b = Bridge(s, script=script_nothing)
    task_id = b.check()["task_id"]
    s.engine.expire_review(task_id, s.now)
    answer = checked(b.result(task_id))
    assert answer["status"] == "unresolved" and answer["needs_person"] is True
def test_a_failed_task_is_unresolved_never_an_answer():
    s = Stack()
    b = Bridge(s, workflow=False)
    task_id = b.check()["task_id"]
    s.tasks.update(task_id, expected_version=3, expected_state="QUEUED", to_state="FAILED", reason_code="retries_exhausted", now=s.now)
    answer = checked(b.result(task_id))
    assert answer["status"] == "unresolved" and answer["needs_person"] is True and b.records == []
def test_a_decided_task_with_no_result_on_file_fails_closed():
    s = Stack()
    b = Bridge(s)
    task_id = b.check()["task_id"]
    s.accept(task_id)
    s.packets.delete(task_id)
    assert checked(b.result(task_id)) == {"version": 2, "status": "unavailable", "reason_code": "result_missing", "case_offer": False, "needs_person": False}
# ------------------------------------------------------------------ the route: switch and error mapping
def ctx_of(s=None):
    return Bridge(s or Stack()).ctx
def enabled():
    return Settings(enabled=True)
def body(**fields):
    return json.dumps({"patient_ref": PATIENT_REF, "procedure_id": "scan", "conversation_id": CONVERSATION, **fields})
def test_a_disabled_route_is_a_404_and_builds_nothing():
    def never():
        raise AssertionError("the context must not be built while the feature is off")
    for route in (CHECK_ROUTE, RESULT_ROUTE, "POST /v2/other"):
        assert dispatch(route, body(), Settings(), never) == (404, {"error": "not found"})
def test_an_unknown_route_is_a_404_even_when_enabled():
    assert dispatch("POST /v2/other", body(), enabled(), ctx_of) == (404, {"error": "not found"})
@pytest.mark.parametrize("raw", ["", "{not json", "null-ish", None])
def test_a_body_that_is_not_json_is_a_400(raw):
    assert dispatch(CHECK_ROUTE, raw, enabled(), ctx_of) == (400, {"error": "body must be JSON"})
def test_a_bad_request_is_a_400_that_names_the_field_and_not_the_value():
    status, answer = dispatch(CHECK_ROUTE, body(patient_ref="pr_SECRETVALUEnotvalid"), enabled(), ctx_of)
    assert status == 400 and "patient_ref" in answer["error"] and "SECRETVALUE" not in answer["error"]
def test_an_unexpected_failure_is_a_500_that_says_nothing_and_logs_the_class_only(capsys):
    def broken():
        raise RuntimeError("table careconnect-x not found for Alexandra Testerson")
    status, answer = dispatch(CHECK_ROUTE, body(), enabled(), broken)
    assert (status, answer) == (500, {"error": "internal error"}) and "Alexandra" not in capsys.readouterr().out
def test_a_good_request_is_a_200_with_a_contract_valid_answer():
    status, answer = dispatch(CHECK_ROUTE, body(), enabled(), lambda: Bridge(Stack(), status="true").ctx)
    assert status == 200 and checked(answer)["status"] == "final"
# ------------------------------------------------------------------ through the real handler
KEY = "test-shared-key"  # careconnect:allow-hardcoded: a made-up value the tests use to stand in for the shared key  # pragma: allowlist secret
def http(route, payload, key=KEY):
    return {"version": "2.0", "routeKey": route, "requestContext": {"http": {"method": "POST"}}, "headers": {"x-careconnect-key": key},
            "body": base64.b64encode(payload.encode()).decode(), "isBase64Encoded": True}
def test_the_handler_runs_the_whole_round_trip_when_enabled(monkeypatch):
    monkeypatch.setenv("INVESTIGATION_ENABLED", "true")
    s = Stack()
    b = Bridge(s)
    first = bridge.handle_http(http("POST /v2/prior-auth", body()), expected_key=lambda: KEY, v2_context=lambda: b.ctx)
    assert first["statusCode"] == 200
    pending = checked(json.loads(first["body"]))
    assert pending["status"] == "pending_review"
    s.accept(pending["task_id"])
    result_body = json.dumps({"patient_ref": PATIENT_REF, "task_id": pending["task_id"], "conversation_id": CONVERSATION})
    second = bridge.handle_http(http("POST /v2/prior-auth/result", result_body), expected_key=lambda: KEY, v2_context=lambda: b.ctx)
    assert checked(json.loads(second["body"]))["status"] == "final"
def test_the_handler_asks_for_the_key_first_and_off_means_404(monkeypatch):
    s = Stack()
    b = Bridge(s)
    assert bridge.handle_http(http("POST /v2/prior-auth", body(), key="wrong"), expected_key=lambda: KEY, v2_context=lambda: b.ctx)["statusCode"] == 401
    monkeypatch.delenv("INVESTIGATION_ENABLED", raising=False)
    assert bridge.handle_http(http("POST /v2/prior-auth", body()), expected_key=lambda: KEY, v2_context=lambda: b.ctx)["statusCode"] == 404
    assert b.counters["coverage"] == 0
