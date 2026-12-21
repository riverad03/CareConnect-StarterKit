"""A review goes to the reviewers' queue: one Genesys Cloud workitem, routed to it.
When a review is created (evidence found, or an unknown result: nothing found, or the search stopped at a limit), this module creates one Task
Management workitem in the module's own workbin and worktype. This is where the investigation meets Genesys Cloud's routing.
- The queue: its ID is read at run time from module 01's published SSM parameter (queue_ids, a JSON map of queue key -> ID), by the
  key the scenario pack names (investigation.escalation.queue). Module 01 is applied after this module, so Terraform can't hold
  the ID. If the parameter or the key is missing, the workitem is created without a queue and waits in the workbin.
- The words: fixed text plus the task ID, the criterion ID and the procedure ID. Never a patient name, identifier, date or clinical
  text (minimum necessary). The reviewer opens the review for the detail.
- The preferred agent: when investigation.reviewer_user_id is set it goes in preferredAgentIds. A preference for routing only: it never
  limits who may decide the review (any holder of the reviewer role can).
- Idempotent: externalTag is the task ID, and the workitem is looked up by that tag before it is created (module 02's pattern).
- Never blocking: nothing here raises. A failure is logged by outcome and class name only, and the review and the patient's answer
  carry on. When the review is decided or expires, `close` sets a closed status, then ends the workitem's assignment if ACD is still
  offering it or a person still holds it (terminate: AcdStarted, Alerting, Connected, Held, Parked or Disconnected). In that order: Genesys Cloud
  refuses any update to a terminated workitem. A status alone leaves the interaction with the
  specialist, who is offered it again on every disconnect (found in the sandbox rehearsal, December 2026).
Genesys Cloud calls are untested against a real org (tests use a scripted client). Treat this as unverified until it has run in a sandbox.
"""
from __future__ import annotations
import json
from dataclasses import dataclass
from typing import Any, Callable, Optional
from careconnect_lib import logs
from careconnect_lib.contracts import validate
from . import observability  # noqa: F401  (registers the investigation log fields)
from .schemas import schema
from .store import Task
WORKITEMS = "/api/v2/taskmanagement/workitems"
QUERY_PAGE_SIZE, QUERY_MAX_PAGES = 200, 50
# A person holds the workitem, or ACD is still offering it (Genesys Cloud assignmentState). Terminate ends any of these; a closed status alone
# doesn't: the sandbox rehearsal found closed workitems still queued (AcdStarted, offered on every disconnect) and held (December 2026).
HELD_STATES = ("AcdStarted", "Alerting", "Connected", "Held", "Parked", "Disconnected")
@dataclass(frozen=True)
class EscalationSettings:
    queue_key: str                # the scenario pack's queue key ("" when the pack names none)
    queue_ids_parameter: str      # the SSM parameter module 01 publishes
    workbin_id: str
    worktype_id: str
    preferred_agent_id: str = ""   # optional Genesys Cloud user ID; routing preference only
    @property
    def usable(self) -> bool:
        return bool(self.workbin_id and self.worktype_id)
EVAL_TENANT_PREFIX = "eval-"     # tasks the release harness admits (scripts/release/e_investigation.py): checkable, never offered to a person
NAME_REVIEW, NAME_NO_EVIDENCE = "Evidence review", "Evidence review: no document evidence"
def workitem_text(task: Task, no_evidence: bool = False) -> tuple[str, str]:
    """(name, description): one of two fixed names or descriptions, plus three IDs, and nothing else."""
    name = f"{NAME_NO_EVIDENCE if no_evidence else NAME_REVIEW} {task.task_id}"
    lead = "The evidence search found no answer." if no_evidence else "A review is waiting for a decision."
    description = f"{lead} Task {task.task_id}, criterion {task.criterion_id}, procedure {task.procedure_id}. Open the review for the detail. Demo only."
    return name, description
class Escalation:
    def __init__(self, settings: EscalationSettings, genesys: Any, read_parameter: Callable[[str], str]):
        self.settings, self.genesys, self.read_parameter = settings, genesys, read_parameter
    # ------------------------------------------------------------------ the queue
    def _queue_id(self) -> Optional[str]:
        """The queue's ID, or None when module 01 isn't deployed, the parameter isn't readable, or the key isn't listed."""
        if not self.settings.queue_key or not self.settings.queue_ids_parameter:
            return None
        try:
            ids = json.loads(self.read_parameter(self.settings.queue_ids_parameter))
            found = ids.get(self.settings.queue_key)
        except Exception:     # noqa: BLE001 - a missing parameter or a bad value both mean "no queue yet"
            return None
        return found if isinstance(found, str) and found else None
    # ------------------------------------------------------------------ open
    def _find(self, task_id: str) -> Optional[str]:
        """The task's workitem by worktype and tag. Genesys Cloud's query can answer a filtered page with no entities and an `after` cursor
        when the match sits further on (seen in the sandbox with about 1,200 workitems of the worktype, December 2026), so follow the cursor."""
        body = {"filters": [{"name": "typeId", "type": "String", "operator": "EQ", "values": [self.settings.worktype_id]},
                            {"name": "externalTag", "type": "String", "operator": "EQ", "values": [task_id]}], "pageSize": QUERY_PAGE_SIZE}
        after = None
        for _ in range(QUERY_MAX_PAGES):
            found = self.genesys.post(f"{WORKITEMS}/query", {**body, **({"after": after} if after else {})}, operation="query_workitems") or {}
            entities = found.get("entities") or []
            if entities:
                return entities[0]["id"]
            after = found.get("after")
            if not after:
                return None
        raise RuntimeError("workitem query did not finish")         # never guess "none": the caller logs a failure by class name
    def open(self, task: Task, no_evidence: bool = False) -> str:
        """Create the task's workitem unless it exists. Returns the outcome: created, created_without_queue, exists, not_configured or failed."""
        if not self.settings.usable:
            logs.info("escalation", outcome="not_configured", task_id=task.task_id)
            return "not_configured"
        try:
            existing = self._find(task.task_id)
            if existing:
                logs.info("escalation", outcome="exists", task_id=task.task_id, workitem_id=existing)
                return "exists"
            is_eval = task.tenant.startswith(EVAL_TENANT_PREFIX)
            queue_id = None if is_eval else self._queue_id()       # an eval task's workitem stays in the workbin: no queue, no preferred agent
            name, description = workitem_text(task, no_evidence)
            body = {"name": name, "typeId": self.settings.worktype_id, "workbinId": self.settings.workbin_id, "externalTag": task.task_id,
                    "description": description, **({"queueId": queue_id} if queue_id else {}),
                    **({"preferredAgentIds": [self.settings.preferred_agent_id]} if self.settings.preferred_agent_id and not is_eval else {})}
            validate(schema("escalation_workitem"), body)        # the contract: nothing else leaves AWS
            created = self.genesys.post(WORKITEMS, body, operation="create_workitem")
            outcome = "created" if queue_id else "created_without_queue"
            if is_eval and (created or {}).get("id"):
                self._retire(created["id"], task.task_id)
            logs.info("escalation", outcome=outcome, task_id=task.task_id, criterion_id=task.criterion_id, workitem_id=(created or {}).get("id"))
            return outcome
        except Exception as exc:     # noqa: BLE001 - never blocks the review or the patient's answer; class name only
            logs.warning("escalation", outcome="failed", task_id=task.task_id, error_type=type(exc).__name__)
            return "failed"
    def _retire(self, workitem_id: str, task_id: str) -> None:
        """An eval task's workitem: Genesys Cloud puts a worktype's default queue on every workitem (a create without a queue still ends up
        AcdStarted, sandbox December 2026) and refuses to change the queue. So close it and end the assignment at once: it stays findable
        by tag for the smoke test and is never offered to a person."""
        try:
            status_id = self._closed_status()
            if status_id:
                self.genesys.request("PATCH", f"{WORKITEMS}/{workitem_id}", {"statusId": status_id}, operation="close_workitem")
            self.genesys.post(f"{WORKITEMS}/{workitem_id}/terminate", {}, operation="terminate_workitem")
        except Exception as exc:     # noqa: BLE001 - never blocks; class name only
            logs.warning("escalation", outcome="eval_retire_failed", task_id=task_id, error_type=type(exc).__name__)
    # ------------------------------------------------------------------ close
    def _closed_status(self) -> Optional[str]:
        worktype = self.genesys.get(f"/api/v2/taskmanagement/worktypes/{self.settings.worktype_id}", operation="get_worktype") or {}
        for status in worktype.get("statuses") or []:
            if status.get("category") == "Closed" and status.get("id"):
                return status["id"]
        return None
    def close(self, task_id: str) -> str:
        """End the task's workitem: release whoever holds it, then set a closed status.
        Returns closed, none, no_closed_status, not_configured or failed."""
        if not self.settings.usable:
            return "not_configured"
        try:
            workitem_id = self._find(task_id)
            if not workitem_id:
                logs.info("escalation_close", outcome="none", task_id=task_id)
                return "none"
            item = self.genesys.get(f"{WORKITEMS}/{workitem_id}", operation="get_workitem") or {}
            if item.get("statusCategory") != "Closed":
                # The closed status first: Genesys Cloud refuses any update to a workitem once it is terminated (409, sandbox December 2026).
                status_id = self._closed_status()
                if not status_id:
                    logs.warning("escalation_close", outcome="no_closed_status", task_id=task_id, workitem_id=workitem_id)
                    return "no_closed_status"
                self.genesys.request("PATCH", f"{WORKITEMS}/{workitem_id}", {"statusId": status_id}, operation="close_workitem")
            if item.get("assignmentState") in HELD_STATES:
                # Then end the assignment: a closed status alone leaves it queued or held by a specialist, offered on every disconnect.
                self.genesys.post(f"{WORKITEMS}/{workitem_id}/terminate", {}, operation="terminate_workitem")
                logs.info("escalation_close", outcome="terminated", task_id=task_id, workitem_id=workitem_id)
            logs.info("escalation_close", outcome="closed", task_id=task_id, workitem_id=workitem_id)
            return "closed"
        except Exception as exc:     # noqa: BLE001 - never blocks; class name only
            logs.warning("escalation_close", outcome="failed", task_id=task_id, error_type=type(exc).__name__)
            return "failed"
