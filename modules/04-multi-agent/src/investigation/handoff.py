"""The deterministic handoff: a chat whose answer says needs_person reaches the review queue even if the AVA doesn't hand off.
The AVA is asked to say the message and call its handoff tool, but that is a model following an instruction, and in one sandbox
run it didn't (PN10, December 2026). So the bridge also invokes this function, asynchronously, for every answer with needs_person
true. After a grace period (the AVA's own handoff usually lands within seconds), it reads the conversation with the service
credential and does nothing when:
    - the chat isn't linked to this task (only the bridge's own links count), or has ended
    - a person (an agent or a queue) is already on it, or the AVA's handoff tool already wrote its route
Otherwise it writes the same participant data the AVA's handoff tool writes (route = the pack's queue key, an optional category,
and a fixed summary with the task ID only), then moves the chat to the review queue:
    POST /api/v2/conversations/{id}/participants/{flowParticipantId}/replace/queue   (conversation:communication:blindTransferQueue)
on the inbound flow's participant, which ends the flow and the AVA with it. Sandbox spike (December 2026): the chat reached the
queue and the bot left it about ten seconds later.
This is where AWS reaches back into Genesys Cloud. Logs IDs and outcomes only; never what was said.
"""
from __future__ import annotations
import json
import re
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Optional
from careconnect_lib import logs
from . import observability  # noqa: F401  (registers the investigation log fields)
from .conversations import ConversationLinks

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_TASK = re.compile(r"^tsk_[A-Za-z0-9_-]{32}$")
ROUTE, CATEGORY, SUMMARY = "careconnect.handoff_route", "careconnect.handoff_category", "careconnect.handoff_summary"
PERSON_PURPOSES = ("agent", "acd", "user")
FLOW_PURPOSE = "workflow"          # the inbound message flow that called the AVA (sandbox: purpose "workflow")
CUSTOMER_PURPOSES = ("customer", "external")


@dataclass(frozen=True)
class HandoffSettings:
    queue_key: str                 # the pack's queue key (investigation.escalation.queue): the route module 01's flow knows
    queue_ids_parameter: str       # module 01's published queue IDs
    category: str = ""             # optional: the pack's handoff category for analytics (investigation.escalation.handoff_category)
    grace_seconds: int = 25


def summary(task_id: str) -> str:
    return f"Evidence review {task_id}. Open the review panel for the detail."


def _live(participant: dict) -> bool:
    if participant.get("endTime"):
        return False
    states = [m.get("state") for m in participant.get("messages") or []]
    return not states or any(s not in ("disconnected", "terminated") for s in states)


class Handoff:
    def __init__(self, settings: HandoffSettings, genesys: Any, links: ConversationLinks, read_parameter: Callable[[str], str],
                 sleep: Callable[[float], None] = time.sleep):
        self.settings, self.genesys, self.links, self.read_parameter, self.sleep = settings, genesys, links, read_parameter, sleep

    def _queue_id(self) -> Optional[str]:
        try:
            found = json.loads(self.read_parameter(self.settings.queue_ids_parameter)).get(self.settings.queue_key)
        except Exception:     # noqa: BLE001 - no module 01, or the key isn't there
            return None
        return found if isinstance(found, str) and found else None

    def run(self, event: dict) -> str:
        """Returns the outcome: transferred, handed_off_by_ava, with_a_person, chat_ended, not_linked, no_flow, no_queue,
        not_configured, invalid or failed."""
        conversation_id, task_id = (event or {}).get("conversation_id"), (event or {}).get("task_id")
        if not (isinstance(conversation_id, str) and _UUID.match(conversation_id) and isinstance(task_id, str) and _TASK.match(task_id)):
            logs.warning("handoff_fallback", outcome="invalid")
            return "invalid"
        outcome = self._run(conversation_id, task_id)
        logs.info("handoff_fallback", outcome=outcome, conversation_id=conversation_id, task_id=task_id)
        return outcome

    def _run(self, conversation_id: str, task_id: str) -> str:
        if not self.settings.queue_key or not self.settings.queue_ids_parameter:
            return "not_configured"
        try:
            link = self.links.get(conversation_id)
            if link is None or link.task_id != task_id:
                return "not_linked"
            self.sleep(self.settings.grace_seconds)          # let the AVA say the message and hand off itself
            if (self.links.get(conversation_id) or link).ended:
                return "chat_ended"
            path = f"/api/v2/conversations/{urllib.parse.quote(conversation_id)}"
            conversation = self.genesys.get(path, operation="get_conversation") or {}
            live = [p for p in conversation.get("participants") or [] if _live(p)]
            customer = next((p for p in live if p.get("purpose") in CUSTOMER_PURPOSES), None)
            if customer is None:
                return "chat_ended"
            if any(p.get("purpose") in PERSON_PURPOSES for p in live):
                return "with_a_person"
            if any((p.get("attributes") or {}).get(ROUTE) for p in conversation.get("participants") or []):
                return "handed_off_by_ava"                   # module 03's tool wrote its route; module 01's flow transfers
            flow = next((p for p in live if p.get("purpose") == FLOW_PURPOSE), None)
            if flow is None:
                return "no_flow"
            queue_id = self._queue_id()
            if queue_id is None:
                return "no_queue"
            attributes = {ROUTE: self.settings.queue_key, SUMMARY: summary(task_id), **({CATEGORY: self.settings.category} if self.settings.category else {})}
            self.genesys.request("PATCH", f"{path}/participants/{urllib.parse.quote(customer['id'])}/attributes", {"attributes": attributes},
                                 operation="set_participant_data")
            self.genesys.post(f"{path}/participants/{urllib.parse.quote(flow['id'])}/replace/queue", {"queueId": queue_id},
                              operation="transfer_to_queue")
            return "transferred"
        except Exception as exc:     # noqa: BLE001 - class name only; the AVA's own handoff may still happen
            logs.warning("handoff_fallback_error", error_type=type(exc).__name__, task_id=task_id)
            return "failed"
