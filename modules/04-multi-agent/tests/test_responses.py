"""Version 2 responses (spec 04-evidence-investigation, task 1.6; part of T14).
A pending response is not a decision. These tests check what a response must not carry,
as well as what it does. Self-contained (E2): the wording below is a copy of the
brief's sentence, not read from the scenario pack.
"""
from __future__ import annotations
import json
from pathlib import Path
import pytest
from careconnect_lib.contracts import InvalidInput, unsupported_keywords, validate
from agent.rules import Decision
from investigation import responses
from investigation.schemas import schema
SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"
TASK = "tsk_" + "B" * 32
MESSAGES = {
    "pending_review": "We need to review additional documentation before we can confirm whether prior authorization is required.",
    "needs_info": "We need more documentation before we can confirm whether prior authorization is required.",
    "unresolved": "We can't confirm right now whether prior authorization is required.",
}
REASONS = {"documented": "Your record already shows it.", "review": "Needs approval first.", "notes": "Needs notes first."}
# ------------------------------------------------------------------ the schemas
@pytest.mark.parametrize("name", ["investigation_request", "investigation_result_request", "investigation_response"])
def test_schemas_use_only_portable_keywords(name):
    assert unsupported_keywords(schema(name)) == []
@pytest.mark.parametrize("name", ["investigation_request", "investigation_result_request", "investigation_response"])
def test_examples_are_checked_with_the_runtime_validator(name):
    for path in sorted((SCHEMAS / "examples").glob(f"{name}.*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if ".invalid." in path.name:
            with pytest.raises(InvalidInput):
                validate(schema(name), payload)
        else:
            validate(schema(name), payload)
def test_every_valid_response_example_also_passes_the_status_rules():
    for path in sorted((SCHEMAS / "examples").glob("investigation_response.*.json")):
        if ".invalid." not in path.name:
            responses.validate_response(json.loads(path.read_text(encoding="utf-8")))
# ------------------------------------------------------------------ pending is not a decision (R11, R12)
@pytest.mark.parametrize("status", responses.OPEN_STATUSES)
def test_an_open_response_has_no_decision_and_offers_no_case(status):
    response = responses.open_response(status, TASK, MESSAGES)
    assert response == {"version": 2, "status": status, "message_id": status, "message": MESSAGES[status],
                        "task_id": TASK, "case_offer": False, "needs_person": status == "unresolved"}
    assert not {"determination", "reason_code", "explanation"} & set(response)
def test_the_pending_wording_is_the_briefs_sentence():
    assert responses.open_response("pending_review", TASK, MESSAGES)["message"] == (
        "We need to review additional documentation before we can confirm whether prior authorization is required.")
@pytest.mark.parametrize("status", responses.OPEN_STATUSES + responses.ERROR_STATUSES)
def test_a_non_final_response_can_not_carry_a_determination(status):
    base = {"version": 2, "status": status, "case_offer": False, "needs_person": status == "unresolved", "task_id": TASK, "message": "Fixed text.", "message_id": "x"}
    for determination in ("not_required", "required", "more_information_needed"):
        with pytest.raises(InvalidInput, match="can't carry a determination"):
            responses.validate_response({**base, "determination": determination})
@pytest.mark.parametrize("status", responses.OPEN_STATUSES + responses.ERROR_STATUSES)
def test_a_non_final_response_can_not_offer_a_case(status):
    response = {"version": 2, "status": status, "case_offer": True, "needs_person": status == "unresolved", "task_id": TASK, "message": "Fixed text.", "message_id": "x"}
    with pytest.raises(InvalidInput, match="can't offer a case"):
        responses.validate_response(response)
@pytest.mark.parametrize("missing", ["task_id", "message", "message_id"])
def test_an_open_response_needs_a_handle_and_its_wording(missing):
    response = responses.open_response("pending_review", TASK, MESSAGES)
    del response[missing]
    with pytest.raises(InvalidInput, match=missing):
        responses.validate_response(response)
def test_pending_is_not_a_version_1_status_or_determination():
    statuses = schema("investigation_response")["properties"]["status"]["enum"]
    assert "pending_review" in statuses and "ok" not in statuses
    assert "pending_review" not in schema("investigation_response")["properties"]["determination"]["enum"]
# ------------------------------------------------------------------ final responses
@pytest.mark.parametrize("reason,determination", [("documented", "not_required"), ("review", "required"), ("notes", "more_information_needed")])
def test_a_final_response_comes_from_the_decision_with_fixed_text(reason, determination):
    response = responses.final_response(Decision(determination, reason), REASONS, case_offer=False)
    assert response == {"version": 2, "status": "final", "determination": determination, "reason_code": reason,
                        "message": REASONS[reason], "case_offer": False, "needs_person": False}
def test_a_final_response_can_carry_the_task_and_a_case_offer():
    response = responses.final_response(Decision("required", "review"), REASONS, case_offer=True, task_id=TASK)
    assert response["task_id"] == TASK and response["case_offer"] is True
def test_a_final_response_without_a_determination_is_refused():
    with pytest.raises(InvalidInput, match="determination"):
        responses.validate_response({"version": 2, "status": "final", "reason_code": "review", "message": "Text.", "case_offer": False, "needs_person": False})
def test_a_reason_with_no_fixed_wording_is_refused():
    with pytest.raises(ValueError, match="no fixed wording"):
        responses.final_response(Decision("required", "no_such_reason"), REASONS, case_offer=False)
# ------------------------------------------------------------------ errors
@pytest.mark.parametrize("status", responses.ERROR_STATUSES)
def test_error_responses_match_version_1_behavior(status):
    assert responses.error_response(status, "agent_unavailable") == {
        "version": 2, "status": status, "reason_code": "agent_unavailable", "case_offer": False, "needs_person": False}
def test_the_builders_refuse_the_wrong_kind_of_status():
    with pytest.raises(ValueError):
        responses.open_response("final", TASK, MESSAGES)
    with pytest.raises(ValueError):
        responses.error_response("pending_review", "x")
# ------------------------------------------------------------------ patient wording
@pytest.mark.parametrize("text", MESSAGES.values())
def test_the_pack_wording_is_allowed(text):
    assert responses.check_wording(text) == text
@pytest.mark.parametrize("text", [
    "Your procedure is approved.", "This is covered by your plan.", "Your plan will pay for this.", "We will call you soon.",
    "A nurse will follow up.", "Expect an answer within two days.", "We'll call back tomorrow.", "It is medically necessary.",
    "We guarantee a result.", "The payment is sent in 3 hours.", "You'll hear back shortly.",
], ids=lambda t: t[:24])
def test_wording_that_promises_something_is_refused(text):
    with pytest.raises(ValueError, match="must not promise"):
        responses.check_wording(text)
def test_the_refusal_does_not_repeat_the_text():
    with pytest.raises(ValueError) as error:
        responses.check_wording("Your procedure is approved.")
    assert "approved" not in str(error.value).replace("approval", "")
@pytest.mark.parametrize("text", ["", "x" * 601, None, 7])
def test_wording_length_and_type(text):
    with pytest.raises(ValueError, match="1 to 600"):
        responses.check_wording(text)
def test_a_promising_message_never_becomes_a_response():
    with pytest.raises(ValueError, match="must not promise"):
        responses.open_response("pending_review", TASK, {"pending_review": "We will call you soon."})
    with pytest.raises(ValueError, match="must not promise"):
        responses.final_response(Decision("required", "review"), {"review": "This is approved."}, case_offer=False)
# ------------------------------------------------------------------ out-of-scope answers keep their existing words
def test_a_version_1_answer_is_wrapped_without_changing_its_words():
    legacy = {"status": "ok", "determination": "required", "explanation": "AI-generated: This one is approved already.", "case_offer": True}
    assert responses.legacy_response(legacy) == {"version": 2, "status": "final", "determination": "required", "reason_code": "legacy_check",
                                                 "message": "AI-generated: This one is approved already.", "case_offer": True, "needs_person": False}   # unchanged, even a word the new wording rule forbids
@pytest.mark.parametrize("status", ["not_found", "unavailable"])
def test_a_version_1_failure_keeps_its_status_and_reason(status):
    assert responses.legacy_response({"status": status, "reason_code": "agent_unavailable"}) == {
        "version": 2, "status": status, "reason_code": "agent_unavailable", "case_offer": False, "needs_person": False}
def test_a_wrapped_answer_still_follows_the_response_rules():
    with pytest.raises(InvalidInput):
        responses.legacy_response({"status": "ok", "determination": "not_required", "explanation": "x" * 601, "case_offer": False})

# ------------------------------------------------------------------ needs_person
def test_a_pending_review_can_ask_for_a_person_and_says_nothing_else_different():
    plain, asked = responses.open_response("pending_review", TASK, MESSAGES), responses.open_response("pending_review", TASK, MESSAGES, needs_person=True)
    assert plain["needs_person"] is False and asked["needs_person"] is True
    assert {k: v for k, v in asked.items() if k != "needs_person"} == {k: v for k, v in plain.items() if k != "needs_person"}
def test_unresolved_always_needs_a_person_and_needs_info_never_does():
    assert responses.open_response("unresolved", TASK, MESSAGES)["needs_person"] is True
    assert responses.open_response("needs_info", TASK, MESSAGES)["needs_person"] is False
    with pytest.raises(InvalidInput, match="can't ask for a person"):
        responses.open_response("needs_info", TASK, MESSAGES, needs_person=True)
@pytest.mark.parametrize("status", ["final", "not_found", "unavailable"])
def test_no_other_status_can_ask_for_a_person(status):
    body = {"version": 2, "status": status, "case_offer": False, "needs_person": True, "determination": "required", "reason_code": "review", "message": "Text."}
    if status != "final":
        body.pop("determination")
    with pytest.raises(InvalidInput):
        responses.validate_response(body)
def test_the_field_is_required_by_the_contract():
    body = responses.open_response("pending_review", TASK, MESSAGES)
    del body["needs_person"]
    with pytest.raises(InvalidInput):
        validate(schema("investigation_response"), body)
