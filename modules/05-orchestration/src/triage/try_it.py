"""Try module 05 on its own: one governed triage note (tier 1), or a real triage run on a conversation (tier 2).

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m triage.try_it --deployment <d> --region <aws-region> [--conversation-id <id>]

Tier 1 (default, foundation + 05): invokes the steps function's AI entry point
with an ai_entry_point.request built from
schemas/examples/ai_entry_point.request.ok.json and synthetic text written for
this driver (made-up details only). The steps function matches the scenario's
rules and asks Amazon Bedrock for the nurse's note through module 12's PHI
guardrail. Prints the guardrail outcome, whether the reply is labeled
AI-generated, the AI audit record ID and the note's length, never its text.

Tier 2 (--conversation-id, foundation + 01 + 05): invokes the entry function
exactly as API Gateway delivers the run_triage data action's request (payload
2.0, the shared key header read from the function's own API key secret), with
schemas/examples/run_triage.input.ok.json for a message conversation waiting in
the triage queue. That runs the whole state machine, which writes the level,
reasons and note to the conversation. Prints the status and the level.

Function names come from SSM (/careconnect/<d>/05-orchestration/).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib.contracts import InvalidInput, validate

from .entry import API_KEY_HEADER   # the header the entry function checks, so the driver sends exactly that

MODULE = "05-orchestration"
SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"

# Synthetic sample for tier 1, written for this driver: made-up details, no patient.
# Keep it plain: the guardrail's prompt-attack filter checks this text too, and an
# aside such as "Not a real person." inside the patient block made it block the call.
SAMPLE_CONTEXT = "Synthetic sample for trying module 05."
SAMPLE_PROMPT = "I have had a mild headache since this morning and I feel a bit tired."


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


def _schema(name: str) -> dict:
    return json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))


def build_request() -> dict:
    """Tier 1: the AI entry point request from the schema example, with the driver's synthetic text, validated."""
    request = json.loads((SCHEMAS / "examples" / "ai_entry_point.request.ok.json").read_text(encoding="utf-8"))
    request.update(context=SAMPLE_CONTEXT, prompt=SAMPLE_PROMPT, conversation_id=None)
    validate(_schema("ai_entry_point.request"), request)
    return request


def build_triage_input(conversation_id: str) -> dict:
    """Tier 2: run_triage input from the schema example, with the real conversation ID, validated."""
    request = json.loads((SCHEMAS / "examples" / "run_triage.input.ok.json").read_text(encoding="utf-8"))
    request["conversation_id"] = conversation_id
    validate(_schema("run_triage.input"), request)
    return request


def entry_event(request: dict, api_key: str) -> dict:
    """The entry function's input exactly as API Gateway delivers the data action's request (HTTP API payload 2.0)."""
    return {"version": "2.0", "routeKey": "POST /triage", "requestContext": {"http": {"method": "POST"}},
            "headers": {API_KEY_HEADER: api_key, "content-type": "application/json"},
            "body": json.dumps(request), "isBase64Encoded": False}


def _invoke(lambda_client: Any, function_name: str, payload: dict) -> tuple[Any, Optional[str]]:
    response = lambda_client.invoke(FunctionName=function_name, Payload=json.dumps(payload).encode())
    body = json.loads(response["Payload"].read() or b"null")
    if response.get("FunctionError"):
        return None, body.get("errorType", "FunctionError") if isinstance(body, dict) else "FunctionError"
    return body, None


def tier1(lam: Any, function_name: str, out: Callable[[str], None]) -> int:
    try:
        request = build_request()
    except InvalidInput as exc:   # field paths and rule names only
        out(f"the request doesn't match schemas/ai_entry_point.request.schema.json: {exc}")
        return 1
    reply, error = _invoke(lam, function_name, request)
    if error:
        out(f"steps function: function error ({error})")
        return 1
    try:
        validate(_schema("ai_entry_point.response"), reply)
    except InvalidInput as exc:
        out(f"the reply doesn't match schemas/ai_entry_point.response.schema.json: {exc}")
        return 1
    out(f"guardrail: {reply['guardrail']}; ai_generated: {'yes' if reply['ai_generated'] else 'no'}; "
        f"record: {reply.get('record_id') or 'none'}")
    out(f"note: {len(reply['text'])} characters (AI-generated, not shown)")
    return 0


def tier2(session: Any, lam: Any, function_name: str, conversation_id: str, out: Callable[[str], None]) -> int:
    try:
        request = build_triage_input(conversation_id)
    except InvalidInput as exc:
        out(f"the request doesn't match schemas/run_triage.input.schema.json: {exc}")
        return 1
    # The shared key, read the way the entry function reads it (never printed).
    env = lam.get_function_configuration(FunctionName=function_name)["Environment"]["Variables"]
    api_key = session.client("secretsmanager").get_secret_value(SecretId=env["TRIAGE_API_KEY_SECRET_ARN"])["SecretString"]
    reply, error = _invoke(lam, function_name, entry_event(request, api_key))
    if error:
        out(f"entry function: function error ({error})")
        return 1
    if reply.get("statusCode") != 200:
        out(f"entry function: HTTP {reply.get('statusCode')}")
        return 1
    result = json.loads(reply.get("body") or "{}")
    out(f"conversation {conversation_id}: triage {result.get('status')}; level {result.get('level')}")
    return 0 if result.get("status") == "ok" else 1


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print) -> int:
    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    found = outputs(session, args.deployment, MODULE)
    wanted = "entry_function_name" if args.conversation_id else "steps_function_name"
    if not found.get(wanted):
        out(f"module 05 isn't deployed for {args.deployment} (missing output {wanted}): run scripts/try.py {MODULE}")
        return 2
    lam = session.client("lambda")
    if args.conversation_id:
        return tier2(session, lam, found[wanted], args.conversation_id, out)
    return tier1(lam, found[wanted], out)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the module is deployed in")
    parser.add_argument("--conversation-id", help="tier 2: a message conversation in the triage queue; default: tier 1")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
