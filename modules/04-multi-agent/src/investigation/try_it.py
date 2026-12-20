"""Try the evidence investigation on its own, against a deployed sandbox: the patient's question, a person's review, the answer.
Run from the module folder after applying module 04 with investigation.enabled and loading the documents:
    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt python -m investigation.try_it \\
        --deployment <d> --region <aws-region> <command> ...
Commands:
    check  --verify-file F [--procedure-id ID]   verify through module 08, then ask the bridge's version 2 route, as the AVA's tool would
    result --verify-file F --task-id T           ask again about a check (needs a fresh verification of the same patient)
    reviews                                      the reviews assigned to you
    view   --task-id T                           one review, with its evidence (synthetic document text, shown only to you)
    decide --task-id T --action A [--value true|false] [--rationale TEXT]
                                                 accept_value, reject_candidate, request_information or defer
The patient side (check, result) uses the same verification and shared key as bridge.try_it, and prints the status, the fixed
message's ID and the task ID, never the patient_ref or the key. The reviewer side reads your Genesys Cloud access token from the
environment variable GENESYS_REVIEWER_TOKEN (never from a file or an argument, and never printed): the review API resolves it with
Genesys Cloud and requires the scenario's reviewer role and the assignment on every call.
"""
from __future__ import annotations
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Optional
from bridge.handler import API_KEY_HEADER, V2_RESULT_ROUTE_KEY, V2_ROUTE_KEY
from bridge.try_it import EHR_MODULE, MODULE, _invoke, outputs
DEFAULT_PROCEDURE = "knee_mri"
def _event(route: str, request: dict, api_key: str) -> dict:
    method, path = route.split(" ", 1)
    return {"version": "2.0", "routeKey": route, "rawPath": path, "requestContext": {"http": {"method": method, "path": path}},
            "headers": {API_KEY_HEADER: api_key, "content-type": "application/json"}, "body": json.dumps(request), "isBase64Encoded": False}
def _verify(session: Any, deployment: str, verify_file: str, out: Callable[[str], None]) -> Optional[str]:
    try:
        verify_input = json.loads(Path(verify_file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        out(f"couldn't read the verify file ({type(exc).__name__})")
        return None
    ehr = outputs(session, deployment, EHR_MODULE)
    verified, error = _invoke(session.client("lambda"), ehr.get("read_function_name", "-"), {"operation": "verify_patient", "input": verify_input})
    if error or not isinstance(verified, dict) or verified.get("status") != "matched":
        out(f"module 08 verify_patient: {error or (verified or {}).get('status')}")
        return None
    out("module 08 verify_patient: matched")
    return verified["patient_ref"]
def _bridge(session: Any, deployment: str, route: str, request: dict) -> dict:
    lam = session.client("lambda")
    name = outputs(session, deployment, MODULE)["bridge_function_name"]
    env = lam.get_function_configuration(FunctionName=name)["Environment"]["Variables"]
    api_key = session.client("secretsmanager").get_secret_value(SecretId=env["BRIDGE_API_KEY_SECRET_ARN"])["SecretString"]
    reply, error = _invoke(lam, name, _event(route, request, api_key))
    if error:
        return {"error": f"function error ({error})"}
    if reply.get("statusCode") != 200:
        return {"error": f"HTTP {reply.get('statusCode')}"}
    return json.loads(reply.get("body") or "{}")
def _show(answer: dict, out: Callable[[str], None]) -> int:
    if "error" in answer:
        out(f"bridge: {answer['error']}")
        return 1
    out(f"bridge: version {answer.get('version')}; status {answer.get('status')}; message {answer.get('message_id', '-')}; "
        f"determination {answer.get('determination', '-')}; case offered: {'yes' if answer.get('case_offer') else 'no'}; "
        f"needs a person: {'yes' if answer.get('needs_person') else 'no'}")
    if answer.get("task_id"):
        out(f"task: {answer['task_id']}")
    return 0
def _review_api(session: Any, deployment: str, method: str, path: str, body: Optional[dict] = None,
                opener: Callable[..., Any] = urllib.request.urlopen) -> tuple[int, Any]:
    url = outputs(session, deployment, MODULE).get("review_api_url", "-")
    if url == "-":
        return 0, {"error": "the review API isn't deployed (review_api_url is -)"}
    token = os.environ.get("GENESYS_REVIEWER_TOKEN", "")
    if not token:
        return 0, {"error": "set GENESYS_REVIEWER_TOKEN to your Genesys Cloud access token (it is never printed)"}
    request = urllib.request.Request(url.rstrip("/") + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with opener(request, timeout=30) as response:  # nosec B310 - the deployment's own https endpoint
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}
def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print,
        opener: Callable[..., Any] = urllib.request.urlopen) -> int:
    if session is None:
        import boto3
        session = boto3.session.Session(region_name=args.region)
    if args.command in ("check", "result"):
        patient_ref = _verify(session, args.deployment, args.verify_file, out)
        if not patient_ref:
            return 1
        conversation = str(uuid.uuid4())
        if args.command == "check":
            request = {"patient_ref": patient_ref, "procedure_id": args.procedure_id, "conversation_id": conversation}
            return _show(_bridge(session, args.deployment, V2_ROUTE_KEY, request), out)
        request = {"patient_ref": patient_ref, "task_id": args.task_id, "conversation_id": conversation}
        return _show(_bridge(session, args.deployment, V2_RESULT_ROUTE_KEY, request), out)
    if args.command == "reviews":
        status, body = _review_api(session, args.deployment, "GET", "/reviews", opener=opener)
        if status != 200:
            out(f"review API: {status or ''} {body.get('error', '')}".strip())
            return 1
        for r in body.get("reviews") or []:
            out(f"{r.get('task_id')}  criterion {r.get('criterion_id')}  candidate {r.get('candidate')}  verifier {r.get('verifier_status')}  "
                f"review v{r.get('review_version')}")
        if not body.get("reviews"):
            out("no reviews assigned to you")
        return 0
    if args.command == "view":
        status, body = _review_api(session, args.deployment, "GET", f"/reviews/{args.task_id}", opener=opener)
        if status != 200:
            out(f"review API: {status or ''} {body.get('error', '')}".strip())
            return 1
        out(f"task {body.get('task_ref')}  criterion {body.get('criterion_id')}  rules {body.get('policy_version')}  review v{body.get('review_version')}")
        out(f"candidate: {body.get('candidate')}   verifier: {(body.get('verifier') or {}).get('status')}")
        out(f"({body.get('ai_label', 'AI-generated')} the candidate and the interpretations are a model's reading, not a decision.)")
        for e in body.get("evidence") or []:
            out(f"- {e.get('id')} [{e.get('side')}] {e.get('source_type')} {e.get('date')}  {e.get('document')} v{e.get('version')} {e.get('passage')}")
            out(f"    quote (from the stored document): {e.get('quote')}")
            if e.get("interpretation"):
                out(f"    model's reading (AI-generated): {e.get('interpretation')}")
        if body.get("notice"):
            out(f"*** {body['notice']} ***  (nothing in the documents supports any answer; accepting a value is your own reading)")
        for t in body.get("searched") or []:
            out(f"- searched: {t.get('tool')} x{t.get('calls')}")
        for g in body.get("gaps") or []:
            out(f"- gap: {g}")
        if body.get("withheld"):
            out(f"- withheld by the safety check (never read or cited; you may want to look at these documents): {', '.join(body['withheld'])}")
        return 0
    decision = {"action": args.action, "expected_version": None}
    status, view = _review_api(session, args.deployment, "GET", f"/reviews/{args.task_id}", opener=opener)
    if status != 200:
        out(f"review API: {status or ''} {view.get('error', '')}".strip())
        return 1
    decision["expected_version"] = view["review_version"]
    if args.value is not None:
        decision["value"] = args.value
    if args.rationale:
        decision["rationale"] = args.rationale
    status, body = _review_api(session, args.deployment, "POST", f"/reviews/{args.task_id}/decision", decision, opener=opener)
    out(f"review API: {status} {body.get('status') or body.get('error', '')}")
    return 0 if status == 200 else 1
def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--region", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check")
    c.add_argument("--verify-file", required=True)
    c.add_argument("--procedure-id", default=DEFAULT_PROCEDURE)
    r = sub.add_parser("result")
    r.add_argument("--verify-file", required=True)
    r.add_argument("--task-id", required=True)
    sub.add_parser("reviews")
    v = sub.add_parser("view")
    v.add_argument("--task-id", required=True)
    d = sub.add_parser("decide")
    d.add_argument("--task-id", required=True)
    d.add_argument("--action", required=True, choices=["accept_value", "reject_candidate", "request_information", "defer"])
    d.add_argument("--value", choices=["true", "false"])
    d.add_argument("--rationale")
    return run(parser.parse_args(argv))
if __name__ == "__main__":
    sys.exit(main())
