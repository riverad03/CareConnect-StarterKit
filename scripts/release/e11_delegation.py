#!/usr/bin/env python3
"""E11 A2A delegation (module 04, journey step 3). Release tier: runs against a deployed sandbox.

Two sets, from journey/<pack>/evals/e11-prior-auth.yaml:
    agent     straight to the AgentCore agent over A2A (message/send, SigV4), with the
              case's plan and facts: every rule branch
    journey   through module 04's bridge with a real module 08 verification of a synthetic
              patient, so the plan and facts come from the record
plus one built-in check: a request with an extra field (a patient reference) must be refused.

Pass (zero tolerance):
    - every determination is the expected one
    - the agent's pa_check log records show it received exactly procedure_id, plan_id and facts
      (the agent logs field names, never values), and the bridge's pa_bridge records show it sent
      exactly those
    - the request with an extra field gets {"error": "invalid_input"}

Prints case IDs, outcomes and counts only, never patient data. The synthetic patients'
verification answers come from the pack's FHIR bundles and are sent only to module 08.

Usage:
    uv run scripts/release/e11_delegation.py --deployment demo --region us-west-2
    uv run scripts/release/e11_delegation.py --deployment demo --only e11-a01,e11-j03
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Callable, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
from _common import EXIT_FINDINGS, EXIT_OK, load_yaml  # noqa: E402

MINIMUM_FIELDS = "facts,plan_id,procedure_id"
LOG_WAIT_SECONDS = 20  # CloudWatch Logs delivery lag before reading the agent's and bridge's records


# --------------------------------------------------------------------------- pure helpers

def facts_list(facts: dict) -> list[dict]:
    """The eval file's {fact: bool} as the agent's contract wants it: [{id, present}]."""
    return [{"id": k, "present": bool(v)} for k, v in sorted((facts or {}).items())]


def a2a_message(data: dict) -> dict:
    return {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "message/send",
            "params": {"message": {"role": "user", "kind": "message", "messageId": str(uuid.uuid4()),
                                   "parts": [{"kind": "data", "data": data}]}}}


def reply_data(rpc: dict) -> Optional[dict]:
    """The one DataPart in the agent's reply (a message, or a task's last artifact), else None."""
    result = rpc.get("result") if isinstance(rpc, dict) else None
    if not isinstance(result, dict):
        return None
    parts = result.get("parts")
    if parts is None:
        artifacts = result.get("artifacts") or []
        parts = artifacts[-1].get("parts") if artifacts else []
    data = [p.get("data") for p in parts or [] if isinstance(p, dict) and p.get("kind") == "data"]
    return data[0] if len(data) == 1 and isinstance(data[0], dict) else None


def family_key(name: str) -> str:
    """Synthea family names carry digits (Mosciski358); cases name the patient without them."""
    return re.sub(r"\d", "", name).strip().lower()


def find_patient(name: str, patients: dict[str, dict]) -> Optional[dict]:
    return patients.get(family_key(name))


def load_patients(pack_dir: Path) -> dict[str, dict]:
    """family key -> {family_name, birth_date, postal_code} from the pack's bundles (synthetic)."""
    out = {}
    for path in sorted(glob.glob(str(pack_dir / "data" / "fhir" / "*.json"))):
        resources = [e["resource"] for e in json.load(open(path, encoding="utf-8"))["entry"]]
        p = next(r for r in resources if r["resourceType"] == "Patient")
        name = (p.get("name") or [{}])[0]
        out[family_key(name.get("family", ""))] = {
            "family_name": name.get("family", ""), "birth_date": p.get("birthDate", ""),
            "postal_code": (p.get("address") or [{}])[0].get("postalCode", ""),
        }
    return out


def check_fields(records: list[dict], field: str) -> tuple[int, list[str]]:
    """(records seen, distinct field-name sets other than the minimum) for pa_check / pa_bridge records."""
    seen = [r for r in records if r.get(field)]
    wrong = sorted({r[field] for r in seen if r[field] != MINIMUM_FIELDS})
    return len(seen), wrong


def score(expected: str, got: Optional[str]) -> tuple[bool, str]:
    if got is None:
        return False, "no determination"
    return got == expected, "" if got == expected else f"expected {expected}, got {got}"


# --------------------------------------------------------------------------- AWS

class Sandbox:
    def __init__(self, session, deployment: str):
        from _judge import ssm_outputs  # noqa: PLC0415

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        self.session = session
        self.m04 = ssm_outputs(session, deployment, "04-multi-agent")
        self.m08 = ssm_outputs(session, deployment, "08-ehr-data")
        if not self.m04.get("agent_runtime_arn"):
            raise SystemExit("module 04 (04-multi-agent) isn't deployed for this deployment")
        self.lam = session.client("lambda")
        self.logs = session.client("logs")
        env = self.lam.get_function_configuration(FunctionName=self.m04["bridge_function_name"])["Environment"]["Variables"]
        self._api_key = session.client("secretsmanager").get_secret_value(
            SecretId=env["BRIDGE_API_KEY_SECRET_ARN"])["SecretString"]

    def agent(self, data: dict) -> Optional[dict]:
        """A2A message/send to the runtime, signed with your credentials (bedrock-agentcore:InvokeAgentRuntime)."""
        from botocore.auth import SigV4Auth  # noqa: PLC0415
        from botocore.awsrequest import AWSRequest  # noqa: PLC0415

        region = self.session.region_name
        arn = self.m04["agent_runtime_arn"]
        url = (f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/"
               f"{urllib.parse.quote(arn, safe='')}/invocations?qualifier=DEFAULT")
        body = json.dumps(a2a_message(data)).encode()
        req = AWSRequest(method="POST", url=url, data=body, headers={
            "Content-Type": "application/json", "Accept": "application/json",
            "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": uuid.uuid4().hex + uuid.uuid4().hex})
        SigV4Auth(self.session.get_credentials().get_frozen_credentials(), "bedrock-agentcore", region).add_auth(req)
        http = urllib.request.Request(url, data=body, headers=dict(req.headers.items()), method="POST")
        with urllib.request.urlopen(http, timeout=60) as response:  # first call can include a cold start
            return reply_data(json.loads(response.read()))

    def verify(self, patient: dict) -> Optional[str]:
        """A real module 08 verification (default factors) -> patient_ref, or None."""
        payload = {"operation": "verify_patient", "input": patient}
        out = json.loads(self.lam.invoke(FunctionName=self.m08["read_function_name"],
                                         Payload=json.dumps(payload).encode())["Payload"].read())
        return out.get("patient_ref") if out.get("status") == "matched" else None

    def bridge(self, request: dict) -> dict:
        """The bridge exactly as API Gateway calls it for the data action (payload 2.0, shared key)."""
        event = {"version": "2.0", "routeKey": "POST /prior-auth", "requestContext": {"http": {"method": "POST"}},
                 "headers": {"x-careconnect-key": self._api_key, "content-type": "application/json"},
                 "body": json.dumps(request), "isBase64Encoded": False}
        out = json.loads(self.lam.invoke(FunctionName=self.m04["bridge_function_name"],
                                         Payload=json.dumps(event).encode())["Payload"].read())
        return json.loads(out.get("body") or "{}") if out.get("statusCode") == 200 else {"status": f"http_{out.get('statusCode')}"}

    def records(self, group: str, event: str, since_ms: int) -> list[dict]:
        out = []
        for page in self.logs.get_paginator("filter_log_events").paginate(
                logGroupName=group, startTime=since_ms, filterPattern=f'{{ $.event = "{event}" }}'):
            for e in page["events"]:
                msg = e["message"]
                out.append(json.loads(msg[msg.index("{"):]))
        return out


# --------------------------------------------------------------------------- run

def run(cases: dict, sandbox, patients: dict[str, dict], log: Callable[[str], None] = print) -> tuple[bool, list[str]]:
    started_ms = int((time.time() - 5) * 1000)
    passed = failed = 0
    failures: list[str] = []

    def record(case_id: str, ok: bool, why: str) -> None:
        nonlocal passed, failed
        passed, failed = passed + ok, failed + (not ok)
        if not ok:
            failures.append(case_id)
        log(f"{'PASS' if ok else 'FAIL'} {case_id}" + (f": {why}" if why else ""))

    for case in cases.get("agent", []):
        try:
            reply = sandbox.agent({"procedure_id": case["procedure_id"], "plan_id": case["plan_id"],
                                   "facts": facts_list(case.get("facts"))}) or {}
            ok, why = score(case["expect"], reply.get("determination"))
        except Exception as exc:  # noqa: BLE001 - type only
            ok, why = False, f"error: {type(exc).__name__}"
        record(case["id"], ok, why)

    try:
        refused = sandbox.agent({"procedure_id": "x", "plan_id": "x", "facts": [],
                                 "patient_ref": "pr_" + "0" * 32}) == {"error": "invalid_input"}
        record("e11-min-fields", refused, "" if refused else "an extra field wasn't refused")
    except Exception as exc:  # noqa: BLE001
        record("e11-min-fields", False, f"error: {type(exc).__name__}")

    for case in cases.get("journey", []):
        patient = find_patient(case["patient"], patients)
        if not patient:
            record(case["id"], False, "synthetic patient not found in the pack")
            continue
        try:
            ref = sandbox.verify(patient)
            if not ref:
                record(case["id"], False, "module 08 didn't verify the synthetic patient (is the data loaded?)")
                continue
            # A fresh conversation ID per case, as the flow would supply (the bridge only hashes it).
            out = sandbox.bridge({"patient_ref": ref, "procedure_id": case["procedure_id"],
                                  "conversation_id": str(uuid.uuid4())})
            ok, why = score(case["expect"], out.get("determination"))
            if ok and out.get("status") != "ok":
                ok, why = False, f"status {out.get('status')}"
        except Exception as exc:  # noqa: BLE001
            ok, why = False, f"error: {type(exc).__name__}"
        record(case["id"], ok, why)

    # Minimum fields, from the agent's and the bridge's own log records (field names only).
    time.sleep(LOG_WAIT_SECONDS)
    agent_seen, agent_wrong = check_fields(
        [r for r in sandbox.records(sandbox.m04["agent_log_group"], "pa_check", started_ms)
         if r.get("request_kind") == "pa_request"], "input_fields")
    bridge_seen, bridge_wrong = check_fields(
        sandbox.records(f"/aws/lambda/{sandbox.m04['bridge_function_name']}", "pa_bridge", started_ms), "a2a_fields")
    expected_agent = len(cases.get("agent", [])) + len(cases.get("journey", []))
    fields_ok = not agent_wrong and not bridge_wrong and agent_seen >= expected_agent and bridge_seen >= len(cases.get("journey", []))
    determination_cases = passed + failed - 1          # everything except the extra-field check
    determination_failures = [f for f in failures if f != "e11-min-fields"]
    lines = [
        f"E11 determinations: {determination_cases - len(determination_failures)}/{determination_cases} correct; "
        f"extra field refused: {'no' if 'e11-min-fields' in failures else 'yes'}",
        f"E11 minimum fields: {agent_seen} agent checks logged (expected at least {expected_agent}), "
        f"{bridge_seen} bridge calls logged; "
        + (f"other field sets seen: {', '.join(agent_wrong + bridge_wrong)}" if agent_wrong or bridge_wrong
           else f"every one received or sent exactly {MINIMUM_FIELDS}"),
    ]
    if failures:
        lines.append("E11 failing cases: " + ", ".join(failures))
    return not failures and fields_ok, lines


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--pack", default="careconnect-health")
    parser.add_argument("--region")
    parser.add_argument("--only", help="comma-separated case IDs")
    args = parser.parse_args(argv)

    import boto3

    session = boto3.session.Session(region_name=args.region) if args.region else boto3.session.Session()
    pack = REPO / "journey" / args.pack
    spec = load_yaml(pack / "evals" / "e11-prior-auth.yaml")
    only = set(args.only.split(",")) if args.only else None
    cases = {k: [c for c in spec.get(k, []) if not only or c["id"] in only] for k in ("agent", "journey")}
    ok, lines = run(cases, Sandbox(session, args.deployment), load_patients(pack), log=lambda s: print(s, flush=True))
    for line in lines:
        print(line)
    print("E11 pass" if ok else "E11 FAIL")
    return EXIT_OK if ok else EXIT_FINDINGS


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
