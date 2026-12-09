"""Try module 02 on its own: replay an after-call-work event for a real Genesys Cloud conversation, then read back the follow-up work.

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m followup.try_it --deployment <d> --region <aws-region> [--conversation-id <id>] [--wrapup-key <key>]

The function creates workitems on a real conversation, so the driver needs one:

- `--conversation-id`: a conversation in your org (for example one you
  answered and wrapped up). The driver uses its agent participant if there is
  one. It never disconnects a conversation it didn't create.
- Otherwise it creates a callback on the module's stand-in queue
  (try_queue_id, "CareConnect Follow-up (<d>)", created when module 01 isn't
  deployed) with POST /api/v2/conversations/callbacks. The queue has no
  members, so the callback waits and nobody is dialed; the number is a made-up
  one in the 555-01xx range kept for fiction. The driver uses its queue
  participant and disconnects the callback at the end if it's still waiting.

Then it builds the trimmed event the EventBridge rule passes on, from
schemas/examples/acw_event.ok.json, with that conversation and participant, a
wrap-up code from the function's own FOLLOWUP_CONFIG and the current time;
validates it against acw_event; invokes the function as EventBridge does; and
reads the function's table for the workitem IDs and whether FollowUpPlanned was
published. Genesys Cloud calls use the function's own OAuth client secret
(module 12's). Prints IDs, outcomes and counts only. The workitems it creates
stay in the workbin: delete them by the IDs printed (README, Teardown).
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib.contracts import InvalidInput, validate
from careconnect_lib.genesys import GenesysClient, GenesysError

MODULE = "02-event-streaming"
SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
NO_QUEUE = {"", "none"}            # try_queue_id when module 01's wrap-up codes are used
FICTION_NUMBER = "+13125550142"    # 555-01xx: reserved for fiction, never a real line
CUSTOMER_PURPOSES = ("customer", "external")


def outputs(session: Any, deployment: str, module: str) -> dict[str, str]:
    """The module's published SSM outputs, keyed by the last path segment."""
    ssm = session.client("ssm")
    kwargs: dict[str, Any] = {"Path": f"/careconnect/{deployment}/{module}", "Recursive": False}
    values: dict[str, str] = {}
    while True:
        page = ssm.get_parameters_by_path(**kwargs)
        for parameter in page.get("Parameters", []):
            values[parameter["Name"].rsplit("/", 1)[-1]] = parameter["Value"]
        if not page.get("NextToken"):
            return values
        kwargs["NextToken"] = page["NextToken"]


def waiting_in(conversation: dict, queues: set[str]) -> bool:
    """True if the conversation waits in one of `queues` with no agent connected
    (copied from the CareConnect repo's scripts/release/_queues.py)."""
    parts = conversation.get("participants") or []
    in_queue = any(p.get("purpose") == "acd" and p.get("queueId") in queues and not p.get("endTime") for p in parts)
    agent = any(p.get("purpose") == "agent" and not p.get("endTime") for p in parts)
    ended = all(p.get("endTime") for p in parts if p.get("purpose") in CUSTOMER_PURPOSES)
    return in_queue and not agent and not ended


def pick_participant(conversation: dict) -> Optional[str]:
    """The agent participant (a real wrap-up), else the queue participant (a waiting callback)."""
    parts = conversation.get("participants") or []
    for purpose in ("agent", "acd"):
        for p in parts:
            if p.get("purpose") == purpose and p.get("id"):
                return p["id"]
    return None


def pick_code(followup_config: dict, wanted_key: Optional[str]) -> Optional[tuple[str, str]]:
    """(wrap-up code ID, scenario key): the key asked for, else the first key that creates tasks."""
    codes = sorted(followup_config.get("wrapup_codes", {}).items(), key=lambda kv: kv[1]["key"])
    for code_id, entry in codes:
        if (wanted_key and entry["key"] == wanted_key) or (not wanted_key and entry.get("tasks")):
            return code_id, entry["key"]
    return None


def build_event(conversation_id: str, participant_id: str, code_id: str, now_ms: int) -> dict:
    schema = json.loads((SCHEMAS / "acw_event.schema.json").read_text(encoding="utf-8"))
    event = copy.deepcopy(json.loads((SCHEMAS / "examples" / "acw_event.ok.json").read_text(encoding="utf-8")))
    event.update(event_id=str(uuid.uuid4()), conversation_id=conversation_id, participant_id=participant_id,
                 wrapup_code_id=code_id, event_time_ms=now_ms)
    validate(schema, event)
    return event


def read_back(dynamodb: Any, table: str, conversation_id: str, participant_id: str) -> tuple[list[str], bool]:
    """(workitem IDs recorded for this wrap-up, whether FollowUpPlanned was published)."""
    items = dynamodb.query(TableName=table, ConsistentRead=True, KeyConditionExpression="pk = :pk",
                           ExpressionAttributeValues={":pk": {"S": f"WRAPUP#{conversation_id}#{participant_id}"}}
                           ).get("Items", [])
    workitems = [i["workitem_id"]["S"] for i in items if i["sk"]["S"].startswith("TASK#") and "workitem_id" in i]
    published = any(i["sk"]["S"] == "WRAPUP" and "published_at" in i for i in items)
    return workitems, published


def _secret_reader(session: Any) -> Callable[[str], tuple[str, str]]:
    def read(secret_arn: str) -> tuple[str, str]:
        value = json.loads(session.client("secretsmanager").get_secret_value(SecretId=secret_arn)["SecretString"])
        return value["client_id"], value["client_secret"]
    return read


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print,
        genesys: Any = None, clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep) -> int:
    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    found = outputs(session, args.deployment, MODULE)
    if not found.get("followup_function_name"):
        out(f"module 02 isn't deployed for {args.deployment} (missing output followup_function_name): "
            f"run scripts/try.py {MODULE}")
        return 2
    queue_id = found.get("try_queue_id", "none")
    if not args.conversation_id and queue_id in NO_QUEUE:
        out("no stand-in queue (module 01's wrap-up codes are in use): pass --conversation-id of a conversation in your org")
        return 1

    lam = session.client("lambda")
    env = lam.get_function_configuration(FunctionName=found["followup_function_name"])["Environment"]["Variables"]
    cfg, table = json.loads(env["FOLLOWUP_CONFIG"]), env["FOLLOWUP_TABLE"]
    code = pick_code(cfg, args.wrapup_key)
    if code is None:
        out(f"no wrap-up code for {args.wrapup_key or 'a key with tasks'} in the function's configuration")
        return 1
    code_id, key = code
    if genesys is None:
        genesys = GenesysClient(cfg["genesys_region"], args.genesys_secret_arn or cfg["genesys_credentials"],
                                credentials=_secret_reader(session))

    created: Optional[str] = None
    try:
        conversation_id = args.conversation_id
        if not conversation_id:
            # The driver's own conversation: a callback waiting on the stand-in queue.
            body = {"queueId": queue_id, "callbackNumbers": [args.number], "callbackUserName": "CareConnect try"}
            conversation_id = created = genesys.post("/api/v2/conversations/callbacks", body,
                                                     operation="create_conversation")["conversation"]["id"]
            out(f"conversation {conversation_id}: created on the stand-in queue, waiting with no agent")
        participant_id = None
        for _ in range(10):   # a new conversation lists its participants within a few seconds
            participant_id = pick_participant(genesys.get(f"/api/v2/conversations/{conversation_id}",
                                                          operation="get_conversation") or {})
            if participant_id:
                break
            sleep(1)
        if not participant_id:
            out(f"conversation {conversation_id}: no agent or queue participant found")
            return 1

        try:
            event = build_event(conversation_id, participant_id, code_id, int(clock() * 1000))
        except InvalidInput as exc:   # field paths and rule names only
            out(f"the event doesn't match acw_event: {exc}")
            return 1
        response = lam.invoke(FunctionName=found["followup_function_name"], Payload=json.dumps(event).encode())
        raw = response["Payload"].read()
        payload = json.loads(raw) if raw else {}
        if response.get("FunctionError"):
            out(f"function failed ({payload.get('errorType', 'error')}); see its log group")
            return 1
        out(f"function: {payload.get('outcome')} (wrap-up key {key}, participant {participant_id})")
        workitems, published = read_back(session.client("dynamodb"), table, conversation_id, participant_id)
        out(f"workitems: {', '.join(workitems) or 'none'}")
        out(f"FollowUpPlanned published: {'yes' if published else 'no'}")
        return 0 if payload.get("outcome") in ("created", "resumed", "duplicate") else 1
    except GenesysError as exc:   # status and operation only
        out(str(exc))
        return 1
    finally:
        if created:
            try:
                if waiting_in(genesys.get(f"/api/v2/conversations/{created}", operation="get_conversation") or {}, {queue_id}):
                    genesys.request("POST", f"/api/v2/conversations/{created}/disconnect", operation="disconnect")
                    out(f"conversation {created}: disconnected")
                else:
                    out(f"conversation {created}: no longer waiting, left as it is")
            except GenesysError as exc:
                out(f"conversation {created}: couldn't disconnect ({exc}); disconnect it in Genesys Cloud")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the module is deployed in")
    parser.add_argument("--conversation-id", help="a conversation in your org; default: a new one on the stand-in queue")
    parser.add_argument("--wrapup-key", help="scenario wrap-up key to replay; default: the first one that creates tasks")
    parser.add_argument("--number", default=FICTION_NUMBER, help="number for the new conversation (default: a made-up one)")
    parser.add_argument("--genesys-secret-arn", help="OAuth client secret; default: the function's own (module 12's)")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
