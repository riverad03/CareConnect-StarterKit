"""What the investigation writes to logs: IDs, states, reason codes, versions and counts.
The shared logger drops any field that isn't on its allowlist, so a query, a quotation, a
rationale or a document can't be logged by mistake, whatever a caller passes. This module
adds the investigation's own fields to that list, and every one is an identifier, a state or
a number. Exception messages are never logged (the logger writes the class name only).
"""
from __future__ import annotations
from careconnect_lib import logs
SAFE_FIELDS = ("task_id", "state", "from_state", "criterion_id", "stop_reason", "verifier_status", "policy_version", "tool_name", "tokens", "action", "reviewer_id", "review_version",
               "tool_calls", "model_turns", "seq", "packet_fixes", "model_retries", "repeats", "accepted_without_document_evidence", "workitem_id")
logs.register_safe_fields(*SAFE_FIELDS)
logs.set_context(module="04-multi-agent")
def moved(from_state: str, task, reason_code: str) -> None:
    """One line per state change. `task` is the task after the move."""
    logs.info("investigation_move", task_id=task.task_id, from_state=from_state, state=task.state, reason_code=reason_code,
              criterion_id=task.criterion_id, policy_version=task.policy_version, seq=task.version)
