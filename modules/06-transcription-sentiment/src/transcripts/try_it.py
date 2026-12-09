"""Try module 06 on its own: send two sample utterances and the end of a call to the analyzer, then read back what it stored.

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m transcripts.try_it --deployment <d> --region <aws-region>

It works in both modes (transcription.genesys_events true or false), because it
invokes the analyzer directly with the events the EventBridge rule delivers:

1. A new conversation ID (a UUID no Genesys Cloud conversation has).
2. It marks that ID, and only that ID, as a CareConnect conversation in the
   transcript table (the CONV#<id> / META item the analyzer caches). So the
   analyzer makes no Genesys Cloud call for it. The analyzer itself is unchanged:
   every other conversation still gets the participant-data check.
3. Two utterances (one patient, one nurse), built from
   schemas/examples/transcription_event.utterance.json with the synthetic lines
   below, then the end of the session from .ended.json. Each is validated
   against transcription_event first.
4. It reads back the number of UTT# items and the call's sentiment label (META).

The analyzer calls Amazon Comprehend and Comprehend Medical, so a run costs a
few cents. Prints the conversation ID, outcomes and counts only, never the
sample text or what Comprehend found. Settings come from module 06's SSM outputs
(/careconnect/<d>/06-transcription-sentiment/).
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib.contracts import InvalidInput, validate

from .store import TranscriptStore, call_sentiment

MODULE = "06-transcription-sentiment"
SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"

# Synthetic speech written for this driver: made-up details, no patient record.
SAMPLE_UTTERANCES = (
    ("EXTERNAL", 4200, "My knee has ached since Tuesday and the swelling is getting worse."),
    ("INTERNAL", 9800, "Thanks for telling me. How bad is the pain from one to ten?"),
)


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


def _example(name: str) -> dict:
    return json.loads((SCHEMAS / "examples" / f"transcription_event.{name}.json").read_text(encoding="utf-8"))


def build_events(conversation_id: str) -> list[dict]:
    """The events the rule delivers for this conversation: two utterances, then the session end. Validated."""
    schema = json.loads((SCHEMAS / "transcription_event.schema.json").read_text(encoding="utf-8"))
    bodies = []
    for index, (channel, offset, text) in enumerate(SAMPLE_UTTERANCES, start=1):
        body = copy.deepcopy(_example("utterance"))
        body["conversationId"] = body["communicationId"] = conversation_id
        transcript = body["transcripts"][0]
        transcript.update(utteranceId=f"try-{index:04d}", channel=channel, isFinal=True)
        transcript["alternatives"][0].update(offsetMs=offset, transcript=text)
        bodies.append(body)
    ended = copy.deepcopy(_example("ended"))
    ended["conversationId"] = conversation_id
    bodies.append(ended)
    for body in bodies:
        validate(schema, body)
    # The envelope as in tests/test_handler.py; the analyzer reads detail.eventBody.
    return [{"detail": {"eventBody": body}} for body in bodies]


def _invoke(lambda_client: Any, function_name: str, event: dict) -> tuple[Optional[dict], Optional[str]]:
    response = lambda_client.invoke(FunctionName=function_name, Payload=json.dumps(event).encode())
    raw = response["Payload"].read()
    payload = json.loads(raw) if raw else {}
    if response.get("FunctionError"):
        return None, str(payload.get("errorType", "error"))   # the type only: messages aren't printed
    return payload, None


def read_back(dynamodb: Any, table: str, conversation_id: str) -> tuple[int, Optional[str], bool]:
    """(UTT# items stored, the call's sentiment label or None, whether the call has ended)."""
    count, kwargs = 0, {
        "TableName": table, "Select": "COUNT", "ConsistentRead": True,
        "KeyConditionExpression": "pk = :pk AND begins_with(sk, :utt)",
        "ExpressionAttributeValues": {":pk": {"S": f"CALL#{conversation_id}"}, ":utt": {"S": "UTT#"}},
    }
    while True:
        page = dynamodb.query(**kwargs)
        count += int(page.get("Count", 0))
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    meta = dynamodb.get_item(TableName=table, ConsistentRead=True,
                             Key={"pk": {"S": f"CALL#{conversation_id}"}, "sk": {"S": "META"}}).get("Item") or {}
    rolling = call_sentiment(meta) if meta else None
    return count, (rolling or {}).get("label"), "ended_at" in meta


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print) -> int:
    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    found = outputs(session, args.deployment, MODULE)
    missing = [k for k in ("transcript_table_name", "analyzer_function_name") if not found.get(k)]
    if missing:
        out(f"module 06 isn't deployed for {args.deployment} (missing outputs: {', '.join(missing)}): "
            f"run scripts/try.py {MODULE}")
        return 2

    conversation_id = str(uuid.uuid4())
    try:
        events = build_events(conversation_id)
    except InvalidInput as exc:   # field paths and rule names only
        out(f"a sample event doesn't match transcription_event: {exc}")
        return 1

    dynamodb = session.client("dynamodb")
    table = found["transcript_table_name"]
    # D8: mark this driver's own conversation, nothing else, as a CareConnect call.
    TranscriptStore(table, client=dynamodb).remember(conversation_id, True)
    out(f"conversation {conversation_id}: marked as a CareConnect call (this ID only)")

    lam = session.client("lambda")
    for event in events:
        body = event["detail"]["eventBody"]
        what = "session end" if body.get("status") else f"utterance {body['transcripts'][0]['utteranceId']}"
        payload, error = _invoke(lam, found["analyzer_function_name"], event)
        if error:
            out(f"analyzer failed on {what} ({error}); see its log group")
            return 1
        out(f"analyzer: {what} -> {payload.get('outcome')}")

    count, label, ended = read_back(dynamodb, table, conversation_id)
    out(f"transcript table: {count} UTT# items, call sentiment {label or 'none'}, ended: {'yes' if ended else 'no'}")
    return 0 if count == len(SAMPLE_UTTERANCES) and ended else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the module is deployed in")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
