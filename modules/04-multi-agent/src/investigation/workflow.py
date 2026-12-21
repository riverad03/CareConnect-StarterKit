"""What each Step Functions task does. The state machine only sequences these; every decision stays in the pipeline.
    advance        run the automatic steps (start, investigate, validate, verify) until the task waits for a person or ends
    register_wait  the state machine pauses here. Keep its wait token, and release it at once if the person has already decided
    resume         a person decided: apply it, recheck, and (if it holds) send the unchanged request to the specialist
    expire         the wait ran out: EXPIRED, which is not an answer
    release_wait   the review API calls this after it records a decision, to wake the paused execution
Every review gets a workitem, but not while the patient is still in the chat with a person: the specialist has the chat and the review
panel then. After `advance` creates a review, the workitem opens at once when the review has no live chat (no link, a conversation Genesys Cloud
doesn't know, or one that has ended: eval tasks and the harness). For a live chat it opens when the chat ends with the review still open
(`chat_ended`, from Genesys Cloud's customer-end event), unless that chat isn't the review's latest one and the latest is still live (a patient
who came back in a new chat while a specialist has it): the newer chat's end opens it. Opening is idempotent, so whichever of the two runs second changes nothing.
The workitem is closed when `resume` ends the review or `expire` does. None of this ever blocks the task.
Payloads in and out are a task ID and a state name. Nothing the model or a person wrote ever passes through the execution history.
"""
from __future__ import annotations
import re
from datetime import datetime
from typing import Any, Callable, Optional
from careconnect_lib import logs
from .conversations import ConversationLinks, is_conversation_id
from .engine import Engine
from .pipeline import UNKNOWN, Pipeline
from .reviews import ReviewStore, StaleReview
from .store import TaskStore, epoch
from .waits import WaitStore
_TASK = re.compile(r"^tsk_[A-Za-z0-9_-]{32}$")
SendSuccess = Callable[[str, dict], None]            # (wait token, output) -> None
def _task_id(event: Any) -> str:
    task_id = event.get("task_id") if isinstance(event, dict) else None
    if not isinstance(task_id, str) or not _TASK.match(task_id):
        raise ValueError("the event has no valid task_id")
    return task_id
class Workflow:
    def __init__(self, *, pipeline: Pipeline, tasks: TaskStore, reviews: ReviewStore, waits: WaitStore, engine: Engine,
                 send_success: SendSuccess, clock: Callable[[], datetime], wait_ttl_seconds: int, escalation: Optional[Any] = None,
                 links: Optional[ConversationLinks] = None, conversations: Optional[Any] = None):
        self.pipeline, self.tasks, self.reviews, self.waits, self.engine = pipeline, tasks, reviews, waits, engine
        self.send_success, self.clock, self.wait_ttl = send_success, clock, int(wait_ttl_seconds)
        self.escalation = escalation
        self.links, self.conversations = links, conversations
    def _open_workitem(self, task_id: str) -> None:
        task, review = self.tasks.get(task_id), self.reviews.get(task_id)
        if self.escalation is None or task is None or review is None or task.state != "REVIEW_PENDING" or review.status != "pending":
            return
        try:
            self.escalation.open(task, no_evidence=review.candidate == UNKNOWN)
        except Exception as exc:     # noqa: BLE001 - the review and the answer never wait on a workitem
            logs.warning("escalation", outcome="failed", task_id=task_id, error_type=type(exc).__name__)
    def _chat_is_live(self, task_id: str) -> bool:
        """True only when this task's review belongs to a chat the patient is still in. Anything unclear is False (open the workitem)."""
        if self.links is None or self.conversations is None:
            return False
        conversation_id = self.links.conversation_of(task_id)
        if conversation_id is None:
            return False
        link = self.links.get(conversation_id)
        if link is None or link.task_id != task_id or link.ended:
            return False
        return bool(self.conversations.is_live(conversation_id))
    def _newer_chat_is_live(self, task_id: str, conversation_id: str) -> bool:
        """True when the review's latest chat (the last one that asked about it, links.conversation_of) is a different chat that the patient is
        still in. Then the specialist has that chat and the panel, and its own end opens the workitem. Anything unclear is False."""
        if self.conversations is None:
            return False
        latest = self.links.conversation_of(task_id)
        if latest is None or latest == conversation_id:
            return False
        newer = self.links.get(latest)
        if newer is None or newer.task_id != task_id or newer.ended:
            return False
        return bool(self.conversations.is_live(latest))
    def chat_ended(self, event: Any) -> dict:
        """The patient's side of a chat ended (Genesys Cloud's customer-end event). If its review is still open, open the workitem,
        unless a newer chat for the same review is still live: then that chat's end opens it."""
        conversation_id = event.get("conversation_id") if isinstance(event, dict) else None
        if not is_conversation_id(conversation_id) or self.links is None:
            raise ValueError("the event has no valid conversation_id")
        link = self.links.mark_ended(conversation_id)
        if link is None:
            logs.info("chat_ended", outcome="no_review", conversation_id=conversation_id)
            return {"conversation_id": conversation_id, "outcome": "no_review"}
        if self._newer_chat_is_live(link.task_id, conversation_id):
            logs.info("chat_ended", outcome="newer_chat_live", conversation_id=conversation_id, task_id=link.task_id)
            return {"conversation_id": conversation_id, "task_id": link.task_id, "outcome": "newer_chat_live"}
        self._open_workitem(link.task_id)
        logs.info("chat_ended", outcome="checked", conversation_id=conversation_id, task_id=link.task_id)
        return {"conversation_id": conversation_id, "task_id": link.task_id, "outcome": "checked"}
    def _close_workitem(self, task_id: str, ended: tuple[str, ...]) -> None:
        task = self.tasks.get(task_id)
        if self.escalation is None or task is None or task.state in ended:
            return
        try:
            self.escalation.close(task_id)
        except Exception as exc:     # noqa: BLE001
            logs.warning("escalation_close", outcome="failed", task_id=task_id, error_type=type(exc).__name__)
    def _out(self, task_id: str) -> dict:
        task = self.tasks.get(task_id)
        return {"task_id": task_id, "state": task.state if task else "UNKNOWN"}
    def advance(self, event: Any) -> dict:
        task_id = _task_id(event)
        self.pipeline.advance(task_id)
        if self._chat_is_live(task_id):
            logs.info("escalation", outcome="deferred_to_chat_end", task_id=task_id)       # the specialist has the chat; the chat-end event opens it
        else:
            self._open_workitem(task_id)
        return self._out(task_id)
    def register_wait(self, event: Any) -> None:
        task_id = _task_id(event)
        token = event.get("token") if isinstance(event, dict) else None
        if not isinstance(token, str) or not token:
            raise ValueError("the event has no wait token")
        self.waits.put(task_id, token, epoch(self.clock()) + self.wait_ttl)
        task, review = self.tasks.get(task_id), self.reviews.get(task_id)
        # A decision may have landed before the pause began (or the task already moved on): release at once, so nothing waits for a call that already happened.
        if task is None or task.state != "REVIEW_PENDING" or (review is not None and review.status != "pending"):
            self.release_wait(task_id)
    def release_wait(self, task_id: str) -> bool:
        """Wake the paused execution, once. False when nothing was waiting or the pause had already ended."""
        token = self.waits.take(task_id)
        if token is None:
            return False
        try:
            self.send_success(token, {"task_id": task_id})
        except Exception as exc:                          # the execution timed out or was stopped: nothing to wake
            logs.warning("investigation_workflow", outcome="release_failed", task_id=task_id, error_type=type(exc).__name__)
            return False
        logs.info("investigation_workflow", outcome="released", task_id=task_id)
        return True
    def resume(self, event: Any) -> dict:
        task_id = _task_id(event)
        self.pipeline.resume(task_id)
        self._close_workitem(task_id, ended=("REVIEW_PENDING",))      # a stale review that opened a new one keeps its workitem open
        return self._out(task_id)
    def expire(self, event: Any) -> dict:
        task_id = _task_id(event)
        self.waits.take(task_id)                          # the pause is over; the token is useless now
        task = self.engine.expire_review(task_id, self.clock())
        review = self.reviews.get(task_id)
        if task is not None and task.state == "EXPIRED" and review is not None and review.status == "pending":
            try:
                self.reviews.invalidate(task_id, expected_version=review.version, reason_code="expired", now=self.clock())
            except StaleReview:
                pass                                       # a decision landed at the same moment; the task is EXPIRED, so it won't be applied
        if task is not None and task.state == "EXPIRED":
            self._close_workitem(task_id, ended=())
        return self._out(task_id)
