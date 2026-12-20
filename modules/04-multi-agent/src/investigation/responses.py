"""Every version 2 response is built here, from the decision object, never from prose.
Rules this module enforces (the JSON Schema subset can't express them):
- Only `final` carries a determination, and only a decision made by the scenario's
  rules from trusted facts can make one.
- pending_review, needs_info and unresolved are not decisions: no determination,
  case_offer false, and a task_id so the patient can ask again.
- Patient wording is fixed text from the scenario, checked here so it never says
  "approved", "covered" or "paid", and never promises a call or a time.
- needs_person is on every response. It is true only for an answer that is not an answer and needs a person now: unresolved, or a
  pending answer (a review is or will be waiting; the hold wording is used when the pack has it). Never for final, needs_info, not_found or unavailable.
- A pending response is never mapped to not_required, and never reuses version 1's
  more_information_needed.
"""
from __future__ import annotations
import re
from typing import Optional
from careconnect_lib.contracts import InvalidInput, validate
from agent.rules import Decision
from .schemas import schema
OPEN_STATUSES = ("pending_review", "needs_info", "unresolved")
ERROR_STATUSES = ("not_found", "unavailable")
# Wording that would promise an outcome, a payment, a call or a time. A fixed message
# containing one is refused, so a scenario edit can't add a promise by accident.
_PROMISES = re.compile(
    r"\b(approved|covered|covers|paid|pays?|payment|medically necessary|guarantee[sd]?"
    r"|call ?back|call you|contact you|follow(ing)? up|within|shortly|soon|minutes?|hours?|days?)\b", re.IGNORECASE)
def check_wording(text: str) -> str:
    """The text, if it's allowed patient wording. The error never repeats the text."""
    if not isinstance(text, str) or not 1 <= len(text) <= 600:
        raise ValueError("a message must be 1 to 600 characters")
    if _PROMISES.search(text):
        raise ValueError("a message must not promise approval, coverage, payment, a call or a time")
    return text
def validate_response(response: dict) -> dict:
    """Schema check plus the status rules above. Returns the response, or raises InvalidInput."""
    validate(schema("investigation_response"), response)
    status = response["status"]
    if response["needs_person"] and status not in ("pending_review", "unresolved"):
        raise InvalidInput(f"{status} can't ask for a person to take over")
    if status == "unresolved" and not response["needs_person"]:
        raise InvalidInput("unresolved always needs a person")
    if status == "final":
        missing = [f for f in ("determination", "reason_code", "message") if f not in response]
        if missing:
            raise InvalidInput("final response needs " + ", ".join(missing))
        return response
    if "determination" in response:
        raise InvalidInput(f"{status} is not a decision: it can't carry a determination")
    if status in OPEN_STATUSES:
        if response["case_offer"]:
            raise InvalidInput(f"{status} can't offer a case")
        missing = [f for f in ("task_id", "message", "message_id") if f not in response]
        if missing:
            raise InvalidInput(f"{status} response needs " + ", ".join(missing))
    elif response["case_offer"]:
        raise InvalidInput(f"{status} can't offer a case")
    return response
def final_response(decision: Decision, reasons: dict, case_offer: bool, task_id: Optional[str] = None) -> dict:
    """A decision the scenario's rules made. The words are the scenario's fixed reason text."""
    text = reasons.get(decision.reason_code)
    if text is None:
        raise ValueError("no fixed wording for reason " + decision.reason_code)
    response = {"version": 2, "status": "final", "determination": decision.determination,
                "reason_code": decision.reason_code, "message": check_wording(text), "case_offer": bool(case_offer), "needs_person": False}
    if task_id:
        response["task_id"] = task_id
    return validate_response(response)
HOLD = "hold_for_specialist"        # the pack's fixed "please hold" wording for a pending answer that hands the chat to a person
def open_response(status: str, task_id: str, messages: dict, needs_person: bool = False) -> dict:
    """pending_review, needs_info or unresolved: fixed wording, no decision, no case. needs_person: hand the patient to a person now."""
    if status not in OPEN_STATUSES:
        raise ValueError("not an open status")
    message_id = HOLD if status == "pending_review" and needs_person and HOLD in messages else status
    if message_id not in messages:
        raise ValueError("no fixed wording for " + message_id)
    return validate_response({"version": 2, "status": status, "message_id": message_id,
                              "message": check_wording(messages[message_id]), "task_id": task_id, "case_offer": False,
                              "needs_person": bool(needs_person) or status == "unresolved"})
def error_response(status: str, reason_code: str) -> dict:
    """not_found or unavailable, as in version 1: the AVA apologizes and offers a person."""
    if status not in ERROR_STATUSES:
        raise ValueError("not an error status")
    return validate_response({"version": 2, "status": status, "reason_code": reason_code, "case_offer": False, "needs_person": False})
def legacy_response(result: dict) -> dict:
    """A version 1 result wrapped in the version 2 envelope, for procedures and plans outside the investigation's scope.
    Behavior there must not change, so its words are the existing ones (an explanation that may be model text with the AI
    label) and are not put through check_wording, which is for the new fixed messages."""
    if result["status"] in ERROR_STATUSES:
        return error_response(result["status"], result.get("reason_code") or "unavailable")
    return validate_response({"version": 2, "status": "final", "determination": result["determination"], "reason_code": "legacy_check",
                              "message": result["explanation"], "case_offer": bool(result["case_offer"]), "needs_person": False})
