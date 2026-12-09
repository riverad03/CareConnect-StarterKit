"""Lambda entry point: send a reminder when its schedule fires (EventBridge Scheduler).

    send:
      1. claim the send                 (store: at most once)
      2. resolve the recipient          (module 08 follow-up grant -> first name, phone)
                                        (demo recipient replaces the address when set)
      3. fill the template              (scenario text, {first_name} only)
      4. hand it to Genesys Cloud       (senders.py: open messaging, SMS or voice)
      5. mark it sent                   (voice: schedule the contact cleanup)
    cleanup_contact (voice only):
      delete the Genesys contact once the dialer has a final result

Outcomes that won't change on retry (no grant, no address, unknown template)
return a reason code. Errors before Genesys accepted the message release the
claim and raise, so Scheduler retries; after that, the claim stays and a retry stops.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Callable, Optional

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, validate
from careconnect_lib.genesys import GenesysClient

from . import planner
from .ehr import FollowupGrants, lambda_invoker
from .senders import Sender, VoiceSender, make_sender
from .store import ReminderStore

logs.register_safe_fields("schedule_name", "template_id", "channel", "genesys_id", "cleanup")
logs.set_context(module="10-proactive-engagement")

CLEANUP_AFTER = timedelta(minutes=30)
CLEANUP_RETRY = timedelta(minutes=30)
MAX_CLEANUP_ATTEMPTS = 12   # about 6 hours; after that the contact stays and the README says how to clear it


class _Fmt(dict):
    """Placeholders other than the ones provided stay empty, so a template can't pull in other data."""

    def __missing__(self, key: str) -> str:
        return ""


def fill(template: str, first_name: str) -> str:
    return template.format_map(_Fmt(first_name=first_name)).strip()


@dataclass
class Runtime:
    config: dict
    store: ReminderStore
    grants: FollowupGrants
    sender: Sender
    planner: Optional[planner.Runtime] = None   # used to schedule voice contact cleanup
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    cfg = json.loads(config.get("REMINDERS_CONFIG"))
    genesys = GenesysClient(cfg["genesys_region"], cfg["genesys_credentials"])
    plan_rt = planner._runtime() if cfg["channel"] == "voice" else None  # noqa: SLF001 - same package
    return Runtime(
        config=cfg,
        store=ReminderStore(config.get("REMINDERS_TABLE")),
        grants=FollowupGrants(cfg["followup_function"], lambda_invoker()),
        sender=make_sender(cfg["channel"], genesys, cfg),
        planner=plan_rt,
    )


def _send(rt: Runtime, due: dict, ids: dict) -> dict:
    cfg, name = rt.config, due["schedule_name"]
    template = (cfg.get("templates") or {}).get(due["template_id"])
    if not template:
        logs.warning("reminder", outcome="skipped", reason_code="unknown_template", **ids)
        return {"outcome": "skipped", "reason_code": "unknown_template"}

    claim = rt.store.claim_send(name, time.time())
    if claim != "claimed":
        logs.info("reminder", outcome="duplicate" if claim == "sent" else "outcome_unknown",
                  reason_code=None if claim == "sent" else "outcome_unknown", **ids)
        if claim == "unknown":
            raise RuntimeError("an earlier attempt may have sent this reminder; not sending again")
        return {"outcome": "duplicate"}

    genesys_accepted = False
    try:
        contact = rt.grants.contact(due["grant_id"], rt.sender.channel)
        if contact.get("status") != "ok":
            rt.store.mark_sent(name)  # nothing to send, ever: don't let a retry try again
            logs.info("reminder", outcome="skipped", reason_code=contact.get("reason_code") or "not_found", **ids)
            return {"outcome": "skipped", "reason_code": contact.get("reason_code") or "not_found"}
        # Demo only: every reminder goes to the presenter's own phone or inbox address.
        address = cfg.get("demo_recipient") or contact.get("address")
        if rt.sender.needs_address and not address:
            rt.store.mark_sent(name)
            logs.info("reminder", outcome="skipped", reason_code="no_address", **ids)
            return {"outcome": "skipped", "reason_code": "no_address"}
        text = fill(template, contact.get("first_name") or "")

        genesys_id = rt.sender.send(name, address if rt.sender.needs_address else None, text)
        genesys_accepted = True
        rt.store.mark_sent(name)
    except Exception as exc:
        if not genesys_accepted:
            rt.store.release_send(name)   # nothing reached the patient: a retry may try again
        logs.exception("reminder_failed", exc, **ids)
        raise

    if isinstance(rt.sender, VoiceSender) and rt.planner is not None:
        planner.schedule_cleanup(rt.planner, name, rt.now() + CLEANUP_AFTER)
    logs.info("reminder", outcome="sent", genesys_id=genesys_id, **ids)
    return {"outcome": "sent", "genesys_id": genesys_id}


def _cleanup(rt: Runtime, due: dict, ids: dict) -> dict:
    if not isinstance(rt.sender, VoiceSender):
        return {"outcome": "skipped", "reason_code": "not_voice"}
    result = rt.sender.cleanup(due["schedule_name"])
    attempt = int(due.get("attempt", 0))
    if result == "pending" and rt.planner is not None and attempt < MAX_CLEANUP_ATTEMPTS:
        # The dialer hasn't finished with this contact yet: check again later.
        planner.schedule_cleanup(rt.planner, due["schedule_name"], rt.now() + CLEANUP_RETRY, attempt + 1)
    logs.info("reminder_cleanup", outcome=result, cleanup=attempt, **ids)
    return {"outcome": result}


def process(event: Any, rt: Runtime) -> dict:
    try:
        validate(planner.schema("reminder_due"), event)
    except InvalidInput as exc:
        logs.warning("reminder", outcome="invalid_event", error_type=type(exc).__name__)
        return {"outcome": "invalid_event"}
    ids = {"schedule_name": event["schedule_name"], "template_id": event.get("template_id"),
           "channel": rt.config["channel"], "conversation_id": event.get("conversation_id")}
    if event["action"] == "cleanup_contact":
        return _cleanup(rt, event, ids)
    return _send(rt, event, ids)


def handler(event: Any, context: Any = None) -> dict:
    return process(event, _runtime())
