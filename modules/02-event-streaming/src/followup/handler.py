"""Lambda entry point: turn a Genesys Cloud wrap-up into care-plan workitems.

EventBridge invokes this asynchronously with the *trimmed* after-call-work
event (see infra/eventbridge.tf: the input transformer drops wrap-up notes,
phone numbers and addresses before the event gets here).

    1. validate the event            (schemas/acw_event.schema.json)
    2. plan tasks and reminders      (planner.py, from the scenario pack)
    3. claim the wrap-up             (store.py: conditional put, so duplicates do nothing)
    4. read careconnect.intent / careconnect.verified from the conversation
    5. create one workitem per task  (skipping any a previous attempt created)
    6. publish FollowUpPlanned       (only when the plan has reminders)
    7. mark the wrap-up done

Any AWS or Genesys failure raises. Lambda retries the async invocation twice,
then sends the event to the dead-letter queue. A retry picks up where the
failed attempt stopped.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, validate
from careconnect_lib.genesys import GenesysClient

from . import planner
from .store import FollowupStore

logs.register_safe_fields("event_id", "participant_id", "wrapup_key", "task_id", "workitem_id",
                          "tasks_created", "tasks_planned", "reminders_planned")
logs.set_context(module="02-event-streaming")

# The only participant data this module reads (module 01's contract).
INTENT_KEY = "careconnect.intent"
VERIFIED_KEY = "careconnect.verified"

EVENT_SOURCE = "careconnect.followup"
EVENT_DETAIL_TYPE = "FollowUpPlanned"


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    # Lambda package: /var/task/followup/handler.py -> /var/task/schemas
    # Module folder:  src/followup/handler.py       -> schemas/
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_schemas_dir() / f"{name}.schema.json").read_text(encoding="utf-8"))


@dataclass
class Runtime:
    config: dict
    store: FollowupStore
    genesys: Any            # GenesysClient or a test double with get/post/get_participant_attributes
    put_events: Callable[[list[dict]], dict]
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    import boto3

    cfg = json.loads(config.get("FOLLOWUP_CONFIG"))
    events = boto3.client("events")
    return Runtime(
        config=cfg,
        store=FollowupStore(config.get("FOLLOWUP_TABLE"), ttl_days=int(cfg.get("idempotency_ttl_days", 7))),
        genesys=GenesysClient(cfg["genesys_region"], cfg["genesys_credentials"]),
        put_events=lambda entries: events.put_events(Entries=entries),
    )


# --------------------------------------------------------------------------- steps

def _conversation_context(rt: Runtime, conversation_id: str) -> tuple[str, bool]:
    found = rt.genesys.get_participant_attributes(conversation_id, [INTENT_KEY, VERIFIED_KEY])
    intent = found.get(INTENT_KEY) or "unknown"
    verified = str(found.get(VERIFIED_KEY, "")).strip().lower() == "true"
    return intent, verified


def _find_existing_workitem(rt: Runtime, tag: str) -> Optional[str]:
    """After a crash between 'create workitem' and 'record it', look the workitem up by its tag."""
    body = {
        "filters": [
            {"name": "typeId", "type": "String", "operator": "EQ", "values": [rt.config["worktype_id"]]},
            {"name": "externalTag", "type": "String", "operator": "EQ", "values": [tag]},
        ],
        "pageSize": 1,
    }
    result = rt.genesys.post("/api/v2/taskmanagement/workitems/query", body, operation="query_workitems") or {}
    entities = result.get("entities") or []
    return entities[0]["id"] if entities else None


def _create_workitem(rt: Runtime, task: planner.PlannedTask, conversation_id: str, intent: str, verified: bool) -> str:
    body = {
        "name": task.title,
        "typeId": rt.config["worktype_id"],
        "workbinId": rt.config["workbin_id"],
        "dateDue": task.date_due,
        "externalTag": task.external_tag,
        "description": planner.workitem_description(conversation_id, intent, verified),
    }
    validate(schema("workitem_create"), body)  # the contract: nothing else leaves AWS
    return rt.genesys.post("/api/v2/taskmanagement/workitems", body, operation="create_workitem")["id"]


def _publish(rt: Runtime, event: dict, plan: planner.Plan, workitem_ids: list[str]) -> None:
    detail = {
        "schema_version": "1",
        "conversation_id": event["conversation_id"],
        "participant_id": event["participant_id"],
        "wrapup_key": plan.wrapup_key,
        "planned_at": planner.iso(rt.now()),
        "task_workitem_ids": workitem_ids,
        "reminders": [{"template_id": r.template_id, "send_at": r.send_at} for r in plan.reminders],
    }
    validate(schema("followup_planned"), detail)
    response = rt.put_events([{
        "Source": EVENT_SOURCE, "DetailType": EVENT_DETAIL_TYPE,
        "EventBusName": rt.config["followup_bus"], "Detail": json.dumps(detail),
    }])
    if response.get("FailedEntryCount"):
        raise RuntimeError("PutEvents rejected the FollowUpPlanned event")


# --------------------------------------------------------------------------- entry

def process(event: Any, rt: Runtime) -> dict:
    started = time.monotonic()
    ids = {}
    try:
        validate(schema("acw_event"), event)
    except InvalidInput as exc:
        # A malformed event won't fix itself on retry, so don't raise.
        logs.warning("followup", outcome="invalid_event", error_type=type(exc).__name__)
        return {"outcome": "invalid_event"}

    ids = {"event_id": event["event_id"], "conversation_id": event["conversation_id"],
           "participant_id": event["participant_id"]}
    plan = planner.plan(event, rt.config)
    if plan is None:
        # Only CareConnect codes pass the rule, so this means the mapping changed.
        # unknown_wrap_up_code is "ignore" in v1. The code's name isn't logged.
        logs.info("followup", outcome="ignored", **ids)
        return {"outcome": "ignored"}

    conv, part = event["conversation_id"], event["participant_id"]
    state = rt.store.claim(conv, part)
    if state == "done":
        logs.info("followup", outcome="duplicate", wrapup_key=plan.wrapup_key, **ids)
        return {"outcome": "duplicate", "wrapup_key": plan.wrapup_key}

    try:
        intent, verified = _conversation_context(rt, conv) if plan.tasks else ("unknown", False)
        workitem_ids: list[str] = []
        created = 0
        for task in plan.tasks:
            status, workitem_id = rt.store.begin_task(conv, part, task.task_id)
            if status == "creating":
                workitem_id = _find_existing_workitem(rt, task.external_tag)
            if workitem_id is None:
                workitem_id = _create_workitem(rt, task, conv, intent, verified)
                created += 1
                logs.info("workitem_created", task_id=task.task_id, workitem_id=workitem_id, **ids)
            if status != "created":
                rt.store.finish_task(conv, part, task.task_id, workitem_id)
            workitem_ids.append(workitem_id)

        if plan.reminders and not rt.store.is_published(conv, part):
            _publish(rt, event, plan, workitem_ids)
            rt.store.mark_published(conv, part, planner.iso(rt.now()))
        rt.store.mark_done(conv, part)
    except Exception as exc:
        logs.exception("followup_failed", exc, wrapup_key=plan.wrapup_key, **ids,
                       duration_ms=round((time.monotonic() - started) * 1000))
        raise

    outcome = "created" if state == "new" else "resumed"
    logs.info("followup", outcome=outcome, wrapup_key=plan.wrapup_key, intent_id=intent,
              tasks_planned=len(plan.tasks), tasks_created=created, reminders_planned=len(plan.reminders),
              duration_ms=round((time.monotonic() - started) * 1000), **ids)
    return {"outcome": outcome, "wrapup_key": plan.wrapup_key, "workitem_ids": workitem_ids,
            "tasks_created": created}


def handler(event: Any, context: Any = None) -> dict:
    return process(event, _runtime())
