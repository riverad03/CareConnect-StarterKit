"""Try module 04 on its own: verify a patient through module 08, then call the bridge as Genesys Cloud does.

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m bridge.try_it --deployment <d> --region <aws-region> --verify-file <path> [--procedure-id <id>]

--verify-file (required) is a JSON file with module 08's verify_patient input
for a synthetic patient in your data. The bridge needs a real patient_ref, so
the driver first verifies through module 08's read function, the way module
01's flow does. It never prints the file or the patient_ref.

Then it sends schemas/examples/check_prior_authorization.input.ok.json, with
that patient_ref and a new conversation ID (and --procedure-id if you give
one), to the bridge exactly as API Gateway delivers the Web Services data
action's request: payload 2.0 with the shared key header, read from the
bridge's API key secret. That's the live path (bridge -> module 08 -> the A2A
agent on AgentCore Runtime), not the E10 red-team entry point.

Prints the status, the determination and whether a case is offered. The
explanation is AI-generated text and isn't printed, only its length.
Function names come from SSM (/careconnect/<d>/04-multi-agent/ and /08-ehr-data/).
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib.contracts import InvalidInput, validate

from .handler import API_KEY_HEADER   # the header the bridge checks, so the driver sends exactly that

MODULE = "04-multi-agent"
EHR_MODULE = "08-ehr-data"
GOVERNANCE_MODULE = "12-governance"
SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
EXAMPLE = SCHEMAS / "examples" / "check_prior_authorization.input.ok.json"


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


def build_input(patient_ref: str, procedure_id: Optional[str] = None) -> dict:
    """check_prior_authorization input from the schema example, with the real reference, validated."""
    request = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    request.update(patient_ref=patient_ref, conversation_id=str(uuid.uuid4()))
    if procedure_id:
        request["procedure_id"] = procedure_id
    validate(json.loads((SCHEMAS / "check_prior_authorization.input.schema.json").read_text(encoding="utf-8")), request)
    return request


def bridge_event(request: dict, api_key: str) -> dict:
    """The bridge's input exactly as API Gateway delivers the data action's request (HTTP API payload 2.0)."""
    return {"version": "2.0", "routeKey": "POST /prior-auth", "requestContext": {"http": {"method": "POST"}},
            "headers": {API_KEY_HEADER: api_key, "content-type": "application/json"},
            "body": json.dumps(request), "isBase64Encoded": False}


def _invoke(lambda_client: Any, function_name: str, payload: dict) -> tuple[Any, Optional[str]]:
    response = lambda_client.invoke(FunctionName=function_name, Payload=json.dumps(payload).encode())
    body = json.loads(response["Payload"].read() or b"null")
    if response.get("FunctionError"):
        return None, body.get("errorType", "FunctionError") if isinstance(body, dict) else "FunctionError"
    return body, None


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print) -> int:
    if not args.verify_file:
        out("--verify-file is required: the bridge needs a real patient_ref from module 08's verification "
            "(a JSON file with verify_patient input for a synthetic patient)")
        return 1
    try:
        verify_input = json.loads(Path(args.verify_file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        out(f"couldn't read the verify file ({type(exc).__name__})")
        return 1
    if not isinstance(verify_input, dict):
        out("the verify file must hold one JSON object (module 08's verify_patient input)")
        return 1

    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    mine = outputs(session, args.deployment, MODULE)
    ehr = outputs(session, args.deployment, EHR_MODULE)
    if not mine.get("bridge_function_name"):
        out(f"module 04 isn't deployed for {args.deployment} (missing output bridge_function_name): run scripts/try.py {MODULE}")
        return 2
    if not ehr.get("read_function_name"):
        out(f"module 08 isn't deployed for {args.deployment} (missing output read_function_name): run scripts/try.py {MODULE}")
        return 2

    lam = session.client("lambda")
    verified, error = _invoke(lam, ehr["read_function_name"], {"operation": "verify_patient", "input": verify_input})
    if error:
        out(f"module 08 verify_patient: function error ({error})")
        return 1
    out(f"module 08 verify_patient: {verified.get('status')}")
    if verified.get("status") != "matched" or not verified.get("patient_ref"):
        out("the bridge needs a matched patient: check the verify file against your loaded synthetic data")
        return 1

    try:
        request = build_input(verified["patient_ref"], args.procedure_id)
    except InvalidInput as exc:   # field paths and rule names only
        out(f"the request doesn't match schemas/check_prior_authorization.input.schema.json: {exc}")
        return 1

    # The shared key, read the way the bridge reads it (never printed).
    env = lam.get_function_configuration(FunctionName=mine["bridge_function_name"])["Environment"]["Variables"]
    api_key = session.client("secretsmanager").get_secret_value(SecretId=env["BRIDGE_API_KEY_SECRET_ARN"])["SecretString"]

    out(f"conversation: {request['conversation_id']}; procedure: {request['procedure_id']}")
    reply, error = _invoke(lam, mine["bridge_function_name"], bridge_event(request, api_key))
    if error:
        out(f"bridge: function error ({error})")
        return 1
    if reply.get("statusCode") != 200:
        out(f"bridge: HTTP {reply.get('statusCode')}")
        return 1
    result = json.loads(reply.get("body") or "{}")
    out(f"bridge: status {result.get('status')}; determination {result.get('determination')}; "
        f"case offered: {'yes' if result.get('case_offer') else 'no'}")
    # The agent puts module 12's AI label in front of text the model wrote. Without it, the patient got the scenario's fixed reason
    # text, because the model call failed or the guardrail blocked it (the AI audit log says which). Either way the text isn't shown.
    explanation = result.get("explanation") or ""
    label = outputs(session, args.deployment, GOVERNANCE_MODULE).get("ai_label", "AI-generated")
    source = "written by the model, AI-labeled" if explanation.startswith(label) else \
        "the scenario's fixed text: the model call failed or was blocked (check module 12's AI audit log)"
    out(f"explanation: {len(explanation)} characters, {source}; not shown")
    return 0 if result.get("status") == "ok" else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the modules are deployed in")
    parser.add_argument("--verify-file", help="JSON file with module 08 verify_patient input for a synthetic patient (never printed)")
    parser.add_argument("--procedure-id", help="a procedure ID from your scenario (default: the schema example's)")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
