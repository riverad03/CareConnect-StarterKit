"""The version 2 check and re-entry, behind the bridge's version 2 route. Off unless the feature is on.
Two operations, both with the same shape of answer (responses.py):
    check_v2(request)    a verified patient asks whether a procedure needs advance authorization.
    result_v2(request)   the same patient asks again about an earlier check, by its task ID.
What it does, in order, for a check:
    1. Reads the plan and a status for each fact from module 08 (get_coverage_facts_v2), on the server. Nothing the model or the
       caller says picks the patient: the verified patient reference does.
    2. Outside the investigation's scope (a procedure or plan the scenario doesn't list): the existing check, unchanged.
    3. Facts complete (verified true or false): the unchanged version 1 request to the specialist, which runs the existing rules.
       No task, no search, no model for investigation, no review. The patient gets the scenario's fixed reason text.
    4. A needed fact is unknown, stale or conflicting: one task (or the existing one) and a "pending" answer. Never a decision,
       never a case offer, never a promise of a call or a time.
Re-entry returns the stored final answer once a person has decided, and "pending" until then. It needs the verified patient
reference to belong to the task; a task ID alone returns "not found", the same answer as for a task that doesn't exist.
Every answer says `needs_person`: true when the task is unresolved, failed or expired, or is still open (a review is, or will be, waiting for a
person); false otherwise. The AVA hands the patient to a person when it is true. It never changes what the message says.
A case offer follows the existing rule: only a final answer whose determination the scenario offers a case for, and only if module 08
recorded that check (so a case can never rest on a value the AVA supplied). Pending, needs-info and unresolved answers never offer one.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional
from careconnect_lib import logs
from careconnect_lib.contracts import validate
from . import observability  # noqa: F401  (registers the investigation log fields)
from .coordinator import Coordinator, statuses_from_ehr
from .documents import PacketStore
from .engine import Engine
from .intake import intake
from .conversations import ConversationLinks
from .reviews import ReviewStore
from .responses import error_response, final_response, legacy_response, open_response
from .schemas import schema
from .store import Task, TaskStore, epoch
from agent.rules import Decision
PENDING_STATES = ("RECEIVED", "CHECKED", "QUEUED", "INVESTIGATING", "VALIDATING", "VERIFYING", "REVIEW_PENDING", "RECHECKING")
@dataclass
class Context:
    tenant: str                                           # the deployment name: one idempotency scope per deployment
    procedure_ids: list                                   # the procedures the scenario defines (as in version 1)
    case_offer_for: list                                  # determinations the scenario offers a case for
    coordinator: Coordinator
    engine: Engine
    store: TaskStore
    packets: PacketStore
    reasons: dict                                         # reason code -> fixed patient wording
    messages: dict                                        # pending_review / needs_info / unresolved -> fixed patient wording
    policy_version: str
    ttl_seconds: int
    coverage: Callable[[str], dict]                       # module 08 get_coverage_facts_v2
    legacy: Callable[[dict], dict]                        # the existing version 1 check
    specialist: Callable[[dict], dict]                    # the unchanged version 1 request to the specialist, over A2A
    record: Callable[[str, str, str], bool]               # module 08 record_coverage_check
    on_admitted: Callable[[Task], None]                   # starts the workflow for a new task
    clock: Callable[[], datetime]
    reviews: Optional[ReviewStore] = None                 # kept for callers that pass it; every open review now asks for a person
    links: Optional[ConversationLinks] = None             # links the patient's chat to the task, for the review panel and the chat-end workitem
    handoff: Optional[Callable[[str, str], None]] = None   # (conversation_id, task_id): the deterministic handoff (handoff.py), asynchronous
def _case_offer(ctx: Context, patient_ref: str, procedure_id: str, determination: str) -> bool:
    """Offer a case only for a determination the scenario offers one for, and only when module 08 recorded this check."""
    if determination not in ctx.case_offer_for:
        return False
    try:
        return bool(ctx.record(patient_ref, procedure_id, determination))
    except Exception as exc:     # noqa: BLE001 - by type only: the patient still gets the answer, just no case
        logs.warning("pa_bridge_record_failed", error_type=type(exc).__name__)
        return False
def _link(ctx: Context, conversation_id: str, task: Task) -> None:
    """Remember which chat asked about this task. Never blocks the answer: without a link the workitem simply opens at once."""
    if ctx.links is None:
        return
    try:
        ctx.links.link(conversation_id, task.task_id, epoch(ctx.clock()) + ctx.ttl_seconds)
    except Exception as exc:     # noqa: BLE001 - class name only
        logs.warning("pa_bridge_link_failed", error_type=type(exc).__name__, task_id=task.task_id)

def _hand_off(ctx: Context, conversation_id: str, task: Task, answer: dict) -> dict:
    """An answer with needs_person also starts the deterministic handoff, so the chat reaches the queue even if the AVA doesn't hand off.
    Never blocks or changes the answer."""
    if answer.get("needs_person") is True and ctx.handoff is not None:
        try:
            ctx.handoff(conversation_id, task.task_id)
        except Exception as exc:     # noqa: BLE001 - class name only
            logs.warning("pa_bridge_handoff_failed", error_type=type(exc).__name__, task_id=task.task_id)
    return answer
def _for_task(ctx: Context, task: Task, patient_ref: str) -> dict:
    """The answer for a task as it stands."""
    if task.state == "DECIDED":
        stored = ctx.packets.get_record("result", task.task_id)
        if stored is None:
            return error_response("unavailable", "result_missing")           # decided but no result on file: fail closed
        offer = _case_offer(ctx, patient_ref, task.procedure_id, stored["determination"])
        return final_response(Decision(stored["determination"], stored["reason_code"]), ctx.reasons, offer, task.task_id)
    if task.state == "NEEDS_INFO":
        return open_response("needs_info", task.task_id, ctx.messages)
    if task.state in PENDING_STATES:
        return open_response("pending_review", task.task_id, ctx.messages, needs_person=True)           # every open review hands the chat to a person
    return open_response("unresolved", task.task_id, ctx.messages)             # UNRESOLVED, FAILED, EXPIRED: not an answer
def check_v2(request: dict, ctx: Context) -> dict:
    validate(schema("investigation_request"), request)
    if request["procedure_id"] not in ctx.procedure_ids:
        return error_response("not_found", "unknown_procedure")
    coverage = ctx.coverage(request["patient_ref"])
    if coverage.get("status") != "ok":
        return error_response("not_found", coverage.get("reason_code") or "coverage_not_found")
    plan_id, procedure_id = coverage["plan_id"], request["procedure_id"]
    if not ctx.coordinator.supports(procedure_id, plan_id):
        return legacy_response(ctx.legacy(request))                           # the existing path, untouched
    try:
        statuses = statuses_from_ehr(coverage["facts"])
        result = intake(ctx.coordinator, ctx.engine, tenant=ctx.tenant, subject_key=coverage["subject_key"], procedure_id=procedure_id,
                        plan_id=plan_id, statuses=statuses, policy_version=ctx.policy_version, now=ctx.clock(), ttl_seconds=ctx.ttl_seconds)
    except (ValueError, KeyError):
        return error_response("unavailable", "facts_invalid")
    if result.kind == "complete":
        try:
            reply = ctx.specialist({"procedure_id": procedure_id, "plan_id": plan_id, "facts": list(result.facts)})
            validate(schema("pa_result"), reply)
        except Exception as exc:     # noqa: BLE001 - by type only: the AVA apologizes and offers a person
            logs.warning("pa_bridge_agent_failed", error_type=type(exc).__name__)
            return error_response("unavailable", "agent_unavailable")
        offer = _case_offer(ctx, request["patient_ref"], procedure_id, reply["determination"])
        return final_response(Decision(reply["determination"], reply["reason_code"]), ctx.reasons, offer)
    _link(ctx, request["conversation_id"], result.task)                       # before the workflow starts: it reads the link
    if result.created:
        ctx.on_admitted(result.task)
    logs.info("pa_bridge", outcome="pending" if result.task.state != "DECIDED" else "final", task_id=result.task.task_id, criterion_id=result.task.criterion_id)
    task = ctx.store.get(result.task.task_id) or result.task
    return _hand_off(ctx, request["conversation_id"], task, _for_task(ctx, task, request["patient_ref"]))
def result_v2(request: dict, ctx: Context) -> dict:
    validate(schema("investigation_result_request"), request)
    coverage = ctx.coverage(request["patient_ref"])
    if coverage.get("status") != "ok":
        return error_response("not_found", coverage.get("reason_code") or "coverage_not_found")
    task = ctx.store.get(request["task_id"])
    if task is None or task.subject_key != coverage["subject_key"]:
        return error_response("not_found", "task_not_found")                  # not yours and not there look the same
    _link(ctx, request["conversation_id"], task)
    return _hand_off(ctx, request["conversation_id"], task, _for_task(ctx, task, request["patient_ref"]))
