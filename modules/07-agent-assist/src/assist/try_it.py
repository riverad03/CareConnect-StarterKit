"""Try module 07 on its own: write a short sample call to module 06's transcript table, publish module 06's events for it, and read back the suggestions and the summary.

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m assist.try_it --deployment <d> --region <aws-region> [--wait 60]

Module 07 listens to module 06, so the driver plays module 06's part (06 can be
in AWS-only mode, transcription.genesys_events: false):

1. A new conversation ID.
2. Three utterances (patient, nurse, patient), synthetic lines written for this
   driver, stored in module 06's transcript table in 06's key layout
   (pk = CALL#<id>, sk = UTT#<offset:010d>#<utterance id>; see module 06's
   src/transcripts/store.py).
3. On module 06's insights bus, with source careconnect.transcripts: one
   UtteranceAnalyzed per patient line, then CallEnded. Both are built from this
   module's schemas/examples and validated against its schemas first.
4. It polls module 07's assist table for up to --wait seconds for SUG# items
   (live suggestions) and the SUM item (the draft summary, about 15 s after
   CallEnded).

Your rules and functions then run exactly as on a live call: the knowledge base,
one governed model call per suggestion and one for the summary (module 12's
guardrail and AI audit record). Prints the conversation ID, counts, the red-flag
flag and the summary status only, never transcript, suggestion or summary text.
Settings come from the SSM outputs of modules 06 and 07.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib.contracts import InvalidInput, validate

MODULE = "07-agent-assist"
TRANSCRIPTS_MODULE = "06-transcription-sentiment"
SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
SOURCE = "careconnect.transcripts"   # module 06's events
TTL_SECONDS = 24 * 3600
DONE = {"ready", "unavailable"}

# Synthetic speech written for this driver: made-up details, no patient record.
SAMPLE_UTTERANCES = (
    ("patient", 4200, "I twisted my ankle on the stairs yesterday and it still hurts when I walk."),
    ("nurse", 9800, "Thanks for telling me. Are you able to put any weight on it?"),
    ("patient", 15400, "A little, and the swelling went down after I rested it overnight."),
)


def outputs(session: Any, deployment: str, module: str) -> dict[str, str]:
    """A module's published SSM outputs, keyed by the last path segment."""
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


def _load(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utterance_items(table: str, conversation_id: str, now: float) -> list[dict]:
    """put_item arguments for the sample call, as module 06's put_utterance writes them."""
    items = []
    for index, (channel, offset, text) in enumerate(SAMPLE_UTTERANCES, start=1):
        items.append({"TableName": table, "Item": {
            "pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": f"UTT#{offset:010d}#try-{index:04d}"},
            "channel": {"S": channel}, "text": {"S": text}, "confidence": {"N": "0.95"},
            "truncated": {"BOOL": False}, "entities": {"S": "[]"}, "published": {"BOOL": True},
            "expires_at": {"N": str(int(now) + TTL_SECONDS)}}})
    return items


def build_events(bus: str, conversation_id: str, now: datetime) -> list[dict]:
    """PutEvents entries: UtteranceAnalyzed per patient line, then CallEnded. Validated."""
    analyzed_schema, ended_schema = _load("utterance_analyzed.schema.json"), _load("call_ended.schema.json")
    entries = []
    for index, (channel, offset, _) in enumerate(SAMPLE_UTTERANCES, start=1):
        if channel != "patient":
            continue
        detail = copy.deepcopy(_load("examples/utterance_analyzed.patient.json"))
        detail.update(conversation_id=conversation_id, utterance_id=f"try-{index:04d}", offset_ms=offset,
                      analyzed_at=_iso(now))
        validate(analyzed_schema, detail)
        entries.append({"Source": SOURCE, "DetailType": "UtteranceAnalyzed", "EventBusName": bus, "Detail": json.dumps(detail)})
    ended = copy.deepcopy(_load("examples/call_ended.ok.json"))
    ended.update(conversation_id=conversation_id, utterances=len(SAMPLE_UTTERANCES), ended_at=_iso(now))
    validate(ended_schema, ended)
    entries.append({"Source": SOURCE, "DetailType": "CallEnded", "EventBusName": bus, "Detail": json.dumps(ended)})
    return entries


def assist_state(dynamodb: Any, table: str, conversation_id: str) -> tuple[int, bool, Optional[str]]:
    """(SUG# items, any red flag, the summary's status or None) from the assist table."""
    suggestions, flagged, status = 0, False, None
    kwargs = {"TableName": table, "ConsistentRead": True, "KeyConditionExpression": "pk = :pk",
              "ExpressionAttributeValues": {":pk": {"S": f"CALL#{conversation_id}"}},
              "ProjectionExpression": "sk, red_flag, #s", "ExpressionAttributeNames": {"#s": "status"}}
    while True:
        page = dynamodb.query(**kwargs)
        for item in page.get("Items", []):
            sk = item["sk"]["S"]
            if sk.startswith("SUG#"):
                suggestions += 1
                flagged = flagged or bool(item.get("red_flag", {}).get("BOOL"))
            elif sk == "SUM":
                status = item.get("status", {}).get("S")
        if "LastEvaluatedKey" not in page:
            return suggestions, flagged, status
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print,
        clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep) -> int:
    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    transcripts = outputs(session, args.deployment, TRANSCRIPTS_MODULE)
    mine = outputs(session, args.deployment, MODULE)
    for module, found, keys in ((TRANSCRIPTS_MODULE, transcripts, ("transcript_table_name", "insights_bus_name")),
                                (MODULE, mine, ("assist_table_name",))):
        missing = [k for k in keys if not found.get(k)]
        if missing:
            out(f"module {module[:2]} isn't deployed for {args.deployment} (missing outputs: {', '.join(missing)}): "
                f"run scripts/try.py {MODULE}")
            return 2

    conversation_id = str(uuid.uuid4())
    now = clock()
    try:
        entries = build_events(transcripts["insights_bus_name"], conversation_id, datetime.fromtimestamp(now, timezone.utc))
    except InvalidInput as exc:   # field paths and rule names only
        out(f"a sample event doesn't match this module's schemas: {exc}")
        return 1

    dynamodb = session.client("dynamodb")
    for item in utterance_items(transcripts["transcript_table_name"], conversation_id, now):
        dynamodb.put_item(**item)
    out(f"conversation {conversation_id}: wrote {len(SAMPLE_UTTERANCES)} UTT# items to module 06's transcript table")

    events = session.client("events")
    for entry in entries:
        response = events.put_events(Entries=[entry])
        if response.get("FailedEntryCount"):
            out(f"PutEvents rejected {entry['DetailType']}")
            return 1
    out(f"published {len(entries) - 1} UtteranceAnalyzed and 1 CallEnded on {transcripts['insights_bus_name']}")

    deadline = clock() + args.wait
    while True:
        suggestions, flagged, status = assist_state(dynamodb, mine["assist_table_name"], conversation_id)
        if status in DONE or clock() >= deadline:
            break
        sleep(3)
    out(f"assist table: {suggestions} SUG# items, red_flag {'yes' if flagged else 'no'}, summary {status or 'not yet'}")
    return 0 if status in DONE else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the modules are deployed in")
    parser.add_argument("--wait", type=float, default=60, help="seconds to wait for the summary (default 60)")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
