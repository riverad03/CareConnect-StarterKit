"""Lambda entry point: schedule the reminders in a FollowUpPlanned event (from module 02).

    1. validate the event                    (schemas/followup_planned.schema.json, module 02's contract)
    2. get a follow-up grant from module 08  (once per wrap-up; reused on duplicates)
         - read careconnect.patient_ref from the conversation's participant data
         - exchange it for a grant while the 60-minute session is still live
    3. create one EventBridge Scheduler schedule per reminder
         - name derived from the reminder, so a duplicate event can't add a second one
         - time moved into contact hours, or replaced by the demo delay

Nothing here stores or logs names, addresses or message text.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, validate
from careconnect_lib.genesys import GenesysClient

from . import timing
from .ehr import FollowupGrants, lambda_invoker
from .store import ReminderStore

logs.register_safe_fields("participant_id", "wrapup_key", "schedule_name", "template_id", "channel",
                          "reminders_planned", "reminders_scheduled", "reminders_existing", "demo_delay")
logs.set_context(module="10-proactive-engagement")

# The only participant data this module reads (module 01's contract).
PATIENT_REF_KEY = "careconnect.patient_ref"


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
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
    store: ReminderStore
    genesys: Any                      # get_participant_attributes(...)
    grants: FollowupGrants
    create_schedule: Callable[..., Any]
    conflict: type = field(default=Exception)   # the scheduler client's ConflictException
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    import boto3

    cfg = json.loads(config.get("REMINDERS_CONFIG"))
    scheduler = boto3.client("scheduler")
    return Runtime(
        config=cfg,
        store=ReminderStore(config.get("REMINDERS_TABLE")),
        genesys=GenesysClient(cfg["genesys_region"], cfg["genesys_credentials"]),
        grants=FollowupGrants(cfg["followup_function"], lambda_invoker()),
        create_schedule=scheduler.create_schedule,
        conflict=scheduler.exceptions.ConflictException,
    )


def _grant(rt: Runtime, conversation_id: str, participant_id: str) -> tuple[Optional[str], str]:
    """(grant_id, reason). Reuses the grant from an earlier delivery of the same wrap-up."""
    existing = rt.store.get_plan_grant(conversation_id, participant_id)
    if existing:
        return existing, "reused"
    found = rt.genesys.get_participant_attributes(conversation_id, [PATIENT_REF_KEY])
    patient_ref = found.get(PATIENT_REF_KEY)
    if not patient_ref:
        return None, "no_patient_ref"      # the conversation wasn't verified in module 01
    result = rt.grants.create(patient_ref)
    if result.get("status") != "granted":
        return None, result.get("reason_code") or "grant_refused"   # e.g. session_expired
    return rt.store.save_plan_grant(conversation_id, participant_id, result["grant_id"]), "granted"


def _schedule(rt: Runtime, name: str, when: datetime, payload: dict) -> bool:
    """Create a one-time schedule. Returns False if it already exists (duplicate event)."""
    cfg = rt.config
    validate(schema("reminder_due"), payload)  # IDs only leave this function
    try:
        rt.create_schedule(
            Name=name, GroupName=cfg["schedule_group"],
            ScheduleExpression=f"at({when.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')})",
            ScheduleExpressionTimezone="UTC",
            FlexibleTimeWindow={"Mode": "OFF"},
            ActionAfterCompletion="DELETE",
            KmsKeyArn=cfg["kms_key_arn"],
            Target={
                "Arn": cfg["sender_function_arn"], "RoleArn": cfg["scheduler_role_arn"], "Input": json.dumps(payload),
                "RetryPolicy": {"MaximumEventAgeInSeconds": 900, "MaximumRetryAttempts": 3},
                "DeadLetterConfig": {"Arn": cfg["dead_letter_queue_arn"]},
            },
        )
        return True
    except rt.conflict:
        return False


def schedule_cleanup(rt: Runtime, schedule_name: str, after: datetime, attempt: int = 0) -> bool:
    """Voice only: a one-time schedule that deletes the Genesys contact after the call.

    Each attempt gets its own name: the schedule that is running right now
    still exists until it finishes, so reusing its name would conflict.
    """
    return _schedule(rt, f"{schedule_name.replace('cc-', 'cx-', 1)}-{attempt}", after,
                     {"schema_version": "1", "action": "cleanup_contact", "schedule_name": schedule_name,
                      "attempt": attempt})


def process(event: Any, rt: Runtime) -> dict:
    started = time.monotonic()
    detail = event.get("detail") if isinstance(event, dict) and "detail" in event else event
    try:
        validate(schema("followup_planned"), detail)
    except InvalidInput as exc:
        logs.warning("reminders_plan", outcome="invalid_event", error_type=type(exc).__name__)
        raise  # EventBridge retries, then the rule's dead-letter queue keeps it

    conv, part = detail["conversation_id"], detail["participant_id"]
    ids = {"conversation_id": conv, "participant_id": part, "wrapup_key": detail["wrapup_key"]}
    grant_id, reason = _grant(rt, conv, part)
    if not grant_id:
        logs.info("reminders_plan", outcome="skipped", reason_code=reason, reminders_planned=len(detail["reminders"]), **ids)
        return {"outcome": "skipped", "reason_code": reason}

    cfg, now = rt.config, rt.now()
    scheduled = existing = 0
    for reminder in detail["reminders"]:
        name = timing.schedule_name(cfg["deployment"], conv, part, reminder["template_id"])
        when = timing.send_time(reminder["send_at"], detail["planned_at"], now,
                                contact_hours=cfg.get("contact_hours"), demo_delay_minutes=cfg.get("demo_delay_minutes"))
        payload = {"schema_version": "1", "action": "send", "schedule_name": name, "grant_id": grant_id,
                   "template_id": reminder["template_id"], "conversation_id": conv}
        if _schedule(rt, name, when, payload):
            scheduled += 1
            logs.info("reminder_scheduled", schedule_name=name, template_id=reminder["template_id"], **ids)
        else:
            existing += 1

    outcome = "scheduled" if scheduled else "duplicate"
    logs.info("reminders_plan", outcome=outcome, reason_code=reason, reminders_planned=len(detail["reminders"]),
              reminders_scheduled=scheduled, reminders_existing=existing, demo_delay=bool(cfg.get("demo_delay_minutes")),
              duration_ms=round((time.monotonic() - started) * 1000), **ids)
    return {"outcome": outcome, "scheduled": scheduled, "existing": existing}


def handler(event: Any, context: Any = None) -> dict:
    return process(event, _runtime())
