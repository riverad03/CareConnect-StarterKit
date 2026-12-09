"""Try module 09 on its own: put a conversation on the app's queue, wait for you to answer it, then feed the app sample data.

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m agent_app.try_it --deployment <d> --region <aws-region> --genesys-region <genesys-region> [--wait 300]

The live interaction is the lesson. The driver:

1. creates a callback on the app's queue (widget_queue_id: module 01's, or the
   stand-in "CareConnect Agent App (<d>)", infra/standins.tf) with
   POST /api/v2/conversations/callbacks. The number is a made-up one in the
   555-01xx range kept for fiction.
2. waits up to --wait seconds for an agent to connect. Go on queue, answer it
   in Genesys Cloud and open the app's panel next to the interaction.
3. writes sample items for that conversation into the app's feed tables, in
   the key layout modules 06 and 07 use (three utterances, one suggestion set,
   one summary, all synthetic text written for this driver), and publishes
   UtteranceAnalyzed, AssistSuggested, CallSummarized (labeled AI-generated)
   and CallEnded, built from schemas/examples, on the feed buses. The app's
   push function picks them up as it would from modules 06 and 07.

If nobody answers in time, it disconnects the conversation it created. An
answered conversation is left for you to end and wrap up. Genesys Cloud calls
use module 12's OAuth client secret (or --genesys-secret-arn). Prints IDs,
outcomes and counts only, never the sample text.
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
from careconnect_lib.genesys import GenesysClient, GenesysError

MODULE = "09-agent-app"
GOVERNANCE = "12-governance"
SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
FICTION_NUMBER = "+13125550143"    # 555-01xx: reserved for fiction, never a real line
CUSTOMER_PURPOSES = ("customer", "external")
NEEDED = ("feed_insights_bus_name", "feed_assist_bus_name", "feed_transcript_table_name", "feed_assist_table_name",
          "widget_queue_id")
TRANSCRIPT_SOURCE = "careconnect.transcripts"   # module 06's event source
ASSIST_SOURCE = "careconnect.assist"            # module 07's event source
ITEM_TTL_SECONDS = 24 * 3600

# Synthetic sample conversation, written for this driver: made-up details, no patient.
SAMPLE_UTTERANCES = [
    ("patient", "Hello, I have had a sore throat and a mild cough since Monday."),
    ("nurse", "Thanks for getting in touch. Any fever or trouble breathing?"),
    ("patient", "No fever, I just feel a bit tired."),
]
SAMPLE_ENTITIES = [{"category": "MEDICAL_CONDITION", "text": "sore throat"}]
SAMPLE_SUGGESTION = "Ask how long the cough has lasted and whether it is getting worse."
SAMPLE_SOURCE = {"doc_id": "try-sample", "title": "Synthetic sample passage", "passage": "Ask how long it has lasted."}
SAMPLE_SECTION_TEXT = "Synthetic sample: sore throat and mild cough, no fever."
SAMPLE_SENTIMENT = {"label": "NEUTRAL", "scores": {"positive": 0.1, "negative": 0.2, "neutral": 0.65, "mixed": 0.05}}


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


def agent_connected(conversation: dict) -> bool:
    """An agent participant that is still on the conversation and connected on any of its media."""
    for p in conversation.get("participants") or []:
        if p.get("purpose") != "agent" or p.get("endTime"):
            continue
        media = (p.get("calls") or []) + (p.get("callbacks") or [])
        if p.get("state") == "connected" or any(m.get("state") == "connected" for m in media):
            return True
    return False


def _iso(now: float) -> str:
    return datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _example(name: str) -> dict:
    return copy.deepcopy(json.loads((SCHEMAS / "examples" / name).read_text(encoding="utf-8")))


def _checked(schema_name: str, detail: dict) -> dict:
    validate(json.loads((SCHEMAS / f"{schema_name}.schema.json").read_text(encoding="utf-8")), detail)
    return detail


def build_feed(conversation_id: str, ai_label: str, now: float) -> tuple[list[tuple[str, dict]], list[tuple[str, str, dict]]]:
    """(table items, events) for one conversation.

    Items are (table role, item) in modules 06 and 07's key layout; events are
    (bus role, detail-type, detail), each detail from schemas/examples and validated.
    """
    expires = {"N": str(int(now) + ITEM_TTL_SECONDS)}
    items: list[tuple[str, dict]] = []
    events: list[tuple[str, str, dict]] = []
    utterance_ids = []
    for i, (channel, text) in enumerate(SAMPLE_UTTERANCES):
        utterance_id, offset_ms = str(uuid.uuid4()), 2000 + i * 3000
        utterance_ids.append(utterance_id)
        entities = SAMPLE_ENTITIES if i == 0 else []
        items.append(("transcripts", {
            "pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": f"UTT#{offset_ms:010d}#{utterance_id}"},
            "channel": {"S": channel}, "text": {"S": text}, "confidence": {"N": "0.95"}, "truncated": {"BOOL": False},
            "entities": {"S": json.dumps(entities, separators=(",", ":"))},
            "sentiment": {"S": json.dumps(SAMPLE_SENTIMENT, separators=(",", ":"))},
            "published": {"BOOL": True}, "expires_at": expires}))
        detail = _example("utterance_analyzed.patient.json")
        detail.update(conversation_id=conversation_id, utterance_id=utterance_id, channel=channel, offset_ms=offset_ms,
                      entity_counts={e["category"]: 1 for e in entities}, analyzed_at=_iso(now))
        events.append(("insights", "UtteranceAnalyzed", _checked("utterance_analyzed", detail)))

    set_id = uuid.uuid4().hex
    suggestions = [{"text": SAMPLE_SUGGESTION, "origin": "model", "sources": [SAMPLE_SOURCE]}]
    items.append(("assist", {
        "pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": f"SUG#{int(now * 1000):013d}#{set_id}"},
        "suggestions": {"S": json.dumps(suggestions, separators=(",", ":"))}, "utterance_id": {"S": utterance_ids[0]},
        "red_flag": {"BOOL": False}, "guardrail": {"S": "none"}, "ai_label": {"S": ai_label}, "expires_at": expires}))
    detail = _example("assist_suggested.ok.json")
    detail.update(conversation_id=conversation_id, set_id=set_id, utterance_id=utterance_ids[0], count=len(suggestions),
                  source_doc_ids=[SAMPLE_SOURCE["doc_id"]], red_flag=False, guardrail="none", ai_generated=True, created_at=_iso(now))
    events.append(("assist", "AssistSuggested", _checked("assist_suggested", detail)))

    ended = _example("call_ended.ok.json")
    ended.update(conversation_id=conversation_id, utterances=len(SAMPLE_UTTERANCES), ended_at=_iso(now))
    events.append(("insights", "CallEnded", _checked("call_ended", ended)))

    summary = _example("call_summarized.ready.json")
    sections = {key: SAMPLE_SECTION_TEXT for key in summary["sections"]}
    items.append(("assist", {
        "pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": "SUM"}, "status": {"S": "ready"},
        "sections": {"S": json.dumps(sections, separators=(",", ":"))}, "ai_label": {"S": ai_label}, "expires_at": expires}))
    summary.update(conversation_id=conversation_id, status="ready", follow_up_count=0, guardrail="none",
                   truncated=False, ai_generated=True, created_at=_iso(now))
    events.append(("assist", "CallSummarized", _checked("call_summarized", summary)))
    return items, events


def _secret_reader(session: Any) -> Callable[[str], tuple[str, str]]:
    def read(secret_arn: str) -> tuple[str, str]:
        value = json.loads(session.client("secretsmanager").get_secret_value(SecretId=secret_arn)["SecretString"])
        return value["client_id"], value["client_secret"]
    return read


def feed(session: Any, found: dict, conversation_id: str, ai_label: str, now: float, out: Callable[[str], None]) -> int:
    try:
        items, events = build_feed(conversation_id, ai_label, now)
    except InvalidInput as exc:   # field paths and rule names only
        out(f"a sample event doesn't match its schema: {exc}")
        return 1
    tables = {"transcripts": found["feed_transcript_table_name"], "assist": found["feed_assist_table_name"]}
    buses = {"insights": found["feed_insights_bus_name"], "assist": found["feed_assist_bus_name"]}
    sources = {"insights": TRANSCRIPT_SOURCE, "assist": ASSIST_SOURCE}
    dynamodb = session.client("dynamodb")
    for role, item in items:
        dynamodb.put_item(TableName=tables[role], Item=item)
    kinds = [item["sk"]["S"].split("#", 1)[0] for _, item in items]
    out(f"backlog: {kinds.count('UTT')} utterances, {kinds.count('SUG')} suggestion set, {kinds.count('SUM')} summary written")
    events_client = session.client("events")
    failed = 0
    counts: dict[str, int] = {}
    for bus, detail_type, detail in events:
        response = events_client.put_events(Entries=[{"Source": sources[bus], "DetailType": detail_type,
                                                       "Detail": json.dumps(detail), "EventBusName": buses[bus]}])
        failed += int(response.get("FailedEntryCount", 0))
        counts[detail_type] = counts.get(detail_type, 0) + 1
    out("events published: " + ", ".join(f"{k} {v}" for k, v in counts.items()) + (f" ({failed} failed)" if failed else ""))
    return 1 if failed else 0


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print, genesys: Any = None,
        clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep) -> int:
    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    found = outputs(session, args.deployment, MODULE)
    missing = [k for k in NEEDED if not found.get(k)]
    if missing:
        out(f"module 09 isn't deployed for {args.deployment} (missing output {missing[0]}): run scripts/try.py {MODULE}")
        return 2
    governance = outputs(session, args.deployment, GOVERNANCE)
    secret_arn = args.genesys_secret_arn or governance.get("genesys_secret_arn")
    if not secret_arn:
        out(f"module 12 isn't deployed for {args.deployment} (missing output genesys_secret_arn): "
            "deploy it or pass --genesys-secret-arn")
        return 2
    ai_label = governance.get("ai_label") or "AI-generated"
    if genesys is None:
        genesys = GenesysClient(args.genesys_region, secret_arn, credentials=_secret_reader(session))

    queue_id = found["widget_queue_id"]
    created: Optional[str] = None
    answered = False
    try:
        body = {"queueId": queue_id, "callbackNumbers": [args.number], "callbackUserName": "CareConnect try"}
        conversation_id = created = genesys.post("/api/v2/conversations/callbacks", body,
                                                 operation="create_conversation")["conversation"]["id"]
        out(f"conversation {conversation_id}: created on the app's queue {queue_id}. Go on queue, answer it and open "
            f"the app's panel (waiting up to {args.wait} s)")
        deadline = clock() + args.wait
        while clock() < deadline:
            if agent_connected(genesys.get(f"/api/v2/conversations/{conversation_id}", operation="get_conversation") or {}):
                answered = True
                break
            sleep(args.poll)
        if not answered:
            out(f"conversation {conversation_id}: nobody answered in {args.wait} s")
            return 1
        out(f"conversation {conversation_id}: an agent is connected")
        sleep(args.settle)   # give the app a moment to sign in and subscribe
        code = feed(session, found, conversation_id, ai_label, clock(), out)
        if code == 0:
            out("the app shows the sample transcript, suggestion and summary. End and wrap up the conversation in Genesys Cloud")
        return code
    except GenesysError as exc:   # status and operation only
        out(str(exc))
        return 1
    finally:
        if created and not answered:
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
    parser.add_argument("--genesys-region", required=True, help="Genesys Cloud region (for example us-west-2)")
    parser.add_argument("--wait", type=int, default=300, help="seconds to wait for an agent to answer (default 300)")
    parser.add_argument("--poll", type=float, default=5.0, help="seconds between checks (default 5)")
    parser.add_argument("--settle", type=float, default=5.0, help="seconds to wait after the answer before feeding the app")
    parser.add_argument("--number", default=FICTION_NUMBER, help="number for the new conversation (default: a made-up one)")
    parser.add_argument("--genesys-secret-arn", help="OAuth client secret; default: module 12's")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
