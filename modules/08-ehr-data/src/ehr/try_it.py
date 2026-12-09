"""Try module 08 on its own: verify a patient through the read function, then read their context.

Run from the module folder (or a copy of it) after `terraform apply` and the data load:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m ehr.try_it --deployment <d> --region <aws-region> [--verify-file <path>]

--verify-file is a JSON file with verify_patient input (schemas/verify_patient.input.schema.json)
for a synthetic patient in your data. Without it, the driver sends
schemas/examples/verify_patient.input.primary.json, which matches no loaded
patient, and reports the outcome.

It invokes the read function the same way a Lambda data action does
({"operation": ..., "input": ...}): verify_patient, then get_patient_context
with the patient_ref on a match. The function name comes from module 08's SSM
outputs (/careconnect/<d>/08-ehr-data/).
Prints statuses and counts only: never the verification answers, the patient_ref or any record field.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib.contracts import InvalidInput, validate

MODULE = "08-ehr-data"
SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
EXAMPLE = SCHEMAS / "examples" / "verify_patient.input.primary.json"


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


def build_input(verify_file: Optional[str]) -> dict:
    """verify_patient input from the user's file or the schema example, validated before it's sent."""
    payload = json.loads(Path(verify_file or EXAMPLE).read_text(encoding="utf-8"))
    validate(json.loads((SCHEMAS / "verify_patient.input.schema.json").read_text(encoding="utf-8")), payload)
    return payload


def invoke(lambda_client: Any, function_name: str, operation: str, payload: dict) -> tuple[Optional[dict], Optional[str]]:
    """(result, None) or (None, error type). The error message isn't returned: it isn't needed here."""
    response = lambda_client.invoke(FunctionName=function_name,
                                    Payload=json.dumps({"operation": operation, "input": payload}).encode())
    body = json.loads(response["Payload"].read() or b"null")
    if response.get("FunctionError"):
        return None, body.get("errorType", "FunctionError") if isinstance(body, dict) else "FunctionError"
    return body, None


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print) -> int:
    try:
        payload = build_input(args.verify_file)
    except InvalidInput as exc:   # field paths and rule names only, never values
        out(f"the verify input doesn't match schemas/verify_patient.input.schema.json: {exc}")
        return 1
    except (OSError, ValueError) as exc:
        out(f"couldn't read the verify input ({type(exc).__name__})")
        return 1

    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    function = outputs(session, args.deployment, MODULE).get("read_function_name")
    if not function:
        out(f"module 08 isn't deployed for {args.deployment} (missing output read_function_name): "
            f"run scripts/try.py {MODULE}")
        return 2

    out(f"input: {'--verify-file' if args.verify_file else 'schema example (matches no loaded patient)'}")
    client = session.client("lambda")
    verified, error = invoke(client, function, "verify_patient", payload)
    if error:
        out(f"verify_patient: function error ({error})")
        return 1
    status = verified.get("status")
    reason = f", reason {verified['reason_code']}" if verified.get("reason_code") else ""
    out(f"verify_patient: {status}{reason}")
    if status != "matched" or not verified.get("patient_ref"):
        return 0

    context, error = invoke(client, function, "get_patient_context", {"patient_ref": verified["patient_ref"]})
    if error:
        out(f"get_patient_context: function error ({error})")
        return 1
    out(f"get_patient_context: {context.get('status')}; active medications: {context.get('active_medication_count', 0)}, "
        f"upcoming appointments: {context.get('upcoming_appointment_count', 0)}")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the module is deployed in")
    parser.add_argument("--verify-file", help="JSON file with verify_patient input for a synthetic patient (never printed)")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
