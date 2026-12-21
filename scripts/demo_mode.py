#!/usr/bin/env python3
"""Get a deployment ready for the next demo. Without --apply it only shows what it would do.
Usage:
    uv run scripts/demo_mode.py --params params/<d>.yaml
    uv run scripts/demo_mode.py --params params/<d>.yaml --apply --expect-records N [--presence available|on_queue]
1. Eval records: runs scripts/release/reset_eval_records.py for the deployment
   and scenario pack, as a dry run (it lists what it would remove and the
   count), or with --apply --expect N (it deletes only when exactly N items are
   selected). It never removes a loaded synthetic record, and it refuses on the
   healthlake and external_fhir backends. A refusal stops demo mode.
2. Queues: lists the test conversations waiting in module 01's CareConnect
   queues with no agent (as scripts/release/clear_queues.py); --apply
   disconnects them.
3. Presence: finds the demo agent by frontdoor.agent_email and shows their
   presence and routing status; --apply sets the presence to the primary
   Available (default) or On Queue. Prints the user's ID, never the email.
4. Bridge warm-up: with --apply, invokes module 04's bridge once with its warm-up event ({"careconnect_warmup": true}), so the first
   prompt authorization question of the demo doesn't pay the first-call-after-idle delay. The bridge answers it at once and
   calls nothing (no EHR, no Genesys Cloud, no model, no task). The dry run only says it would. Skipped when module 04 isn't
   deployed. A failure here is reported and never stops demo mode. (The standing alternative is investigation.bridge_warmup_minutes.)
5. Demo script: prints the first step of journey/<pack>/demo-script.md.
Genesys Cloud calls use module 12's OAuth client. They are reads (the token,
the analytics query and the user search are POSTs that change nothing),
except the queue disconnects and the presence change, which run only with
--apply. In a shared sandbox, ask whoever owns it before deleting records.
Exit codes: 0 = done, 1 = the record reset refused or failed, 2 = usage.
"""
from __future__ import annotations
import argparse
import json
import sys
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "release"))
from _common import EXIT_FINDINGS, EXIT_OK, REPO_ROOT, fail_usage, load_json, load_yaml, rel  # noqa: E402
import params as params_tool  # noqa: E402
import _queues  # noqa: E402
SYSTEM_PRESENCE = {"available": "Available", "on_queue": "On Queue"}
LOOKBACK_HOURS = 48
def first_step(script: Path) -> tuple[str, str]:
    """The first '## Step' heading of the demo script and its first numbered line."""
    heading = ""
    for line in script.read_text(encoding="utf-8").splitlines():
        if not heading:
            if line.startswith("## Step"):
                heading = line.removeprefix("## ").strip()
            continue
        if line.startswith("## "):
            break
        stripped = line.strip()
        if stripped[:1].isdigit() and ". " in stripped[:4]:
            return heading, stripped
    return heading, ""
def queues_step(api, session, deployment: str, apply: bool, out: Callable[[str], None]) -> None:
    try:
        queues = set(_queues.queue_ids(session, deployment).values())
    except RuntimeError:
        out(f"queues: module 01 isn't deployed for '{deployment}'; no CareConnect queues to clear")
        return
    since = datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)
    found = [cid for cid, _ in _queues.open_in_queues(api, queues, since)]
    waiting = []
    for cid in found:
        try:
            conversation = api("GET", f"/api/v2/conversations/{cid}")
        except urllib.error.HTTPError as exc:
            out(f"  skip {cid}: HTTP {exc.code}")
            continue
        if _queues.waiting_in(conversation, queues):
            waiting.append(cid)
    out(f"queues: {len(waiting)} test conversation(s) waiting with no agent, of {len(found)} open "
        f"in the CareConnect queues (last {LOOKBACK_HOURS} hours)")
    for cid, outcome in _queues.disconnect(api, waiting, queues, apply=apply):
        out(f"  {outcome} {cid}")
def presence_step(api, email: Optional[str], apply: bool, presence: str, out: Callable[[str], None]) -> None:
    if not email:
        out("presence: frontdoor.agent_email isn't set; no demo agent to check")
        return
    found = api("POST", "/api/v2/users/search",
                {"query": [{"type": "EXACT", "fields": ["email"], "value": email}]}).get("results") or []
    if not found:
        out("presence: no Genesys Cloud user has frontdoor.agent_email")
        return
    user_id = found[0]["id"]
    routing = api("GET", f"/api/v2/users/{user_id}/routingstatus").get("status")
    current = (api("GET", f"/api/v2/users/{user_id}/presences/PURECLOUD").get("presenceDefinition") or {})
    out(f"presence: user {user_id} is {current.get('systemPresence', 'unknown')} (routing status {routing})")
    wanted = SYSTEM_PRESENCE[presence]
    if not apply:
        out(f"  would set {wanted} (--apply)")
        return
    definitions = api("GET", "/api/v2/presencedefinitions?pageSize=100").get("entities") or []
    matches = [d for d in definitions if d.get("systemPresence") == wanted]
    choice = next((d for d in matches if d.get("primary")), matches[0] if matches else None)
    if choice is None:
        out(f"  no {wanted} presence in the org; presence unchanged")
        return
    api("PATCH", f"/api/v2/users/{user_id}/presences/PURECLOUD", {"presenceDefinition": {"id": choice["id"]}})
    after = api("GET", f"/api/v2/users/{user_id}/routingstatus").get("status")
    out(f"  set {wanted}; routing status now {after}")
WARMUP_EVENT = {"careconnect_warmup": True}      # what module 04's bridge answers at once (src/bridge/handler.py)
def warmup_step(session, deployment: str, apply: bool, out: Callable[[str], None]) -> None:
    function = f"careconnect-{deployment}-04-pa-bridge"
    if not apply:
        out(f"bridge: would invoke {function} once with the warm-up event (--apply); it calls nothing and changes nothing")
        return
    try:
        response = session.client("lambda").invoke(FunctionName=function, Payload=json.dumps(WARMUP_EVENT).encode())
        answer = json.loads(response["Payload"].read() or b"{}")
        failed = bool(response.get("FunctionError")) or answer.get("status") != "warm"
        out(f"bridge: {function} {'did not answer the warm-up' if failed else 'warmed (one invocation)'}")
    except Exception as exc:  # noqa: BLE001 - report the class only; a warm-up never stops demo mode
        name = type(exc).__name__
        out(f"bridge: module 04 isn't deployed here, nothing to warm" if name == "ResourceNotFoundException"
            else f"bridge: the warm-up failed ({name}); the demo still works, the first answer may be slower")
def run(args, session=None, api=None, reset: Optional[Callable[[list[str]], int]] = None,
        out: Callable[[str], None] = print) -> int:
    if args.apply and args.expect_records is None:
        return fail_usage("--apply needs --expect-records N (the count from the dry run)")
    if not args.params.exists():
        return fail_usage(f"{args.params} not found")
    try:
        raw = load_yaml(args.params)
    except Exception as exc:  # noqa: BLE001 - report YAML errors without their content
        return fail_usage(f"{args.params} is not valid YAML ({type(exc).__name__})")
    findings = params_tool.validate(raw)
    if findings:
        out(f"{args.params}: invalid parameters")
        for finding in findings:
            out(f"  {finding}")
        return EXIT_FINDINGS
    params = params_tool.apply_defaults(load_json(params_tool.SCHEMA_PATH), raw)
    deployment, region = params["deployment"]["name"], params["aws"]["region"]
    pack = params["scenario"]["pack"]
    out(f"demo mode for '{deployment}' (pack {pack}){'' if args.apply else ': dry run, nothing changes'}")
    # 1. Records, through the reset (its own selection and its R2 refusal).
    if reset is None:
        import reset_eval_records  # noqa: PLC0415
        reset = reset_eval_records.main
    reset_args = ["--deployment", deployment, "--region", region, "--pack", pack]
    if args.apply:
        reset_args += ["--apply", "--expect", str(args.expect_records)]
    out("records:")
    if reset(reset_args) != EXIT_OK:
        out("records: the reset refused or failed; demo mode stopped (queues and presence unchanged)")
        return EXIT_FINDINGS
    # 2 and 3. Genesys Cloud, with module 12's OAuth client.
    if session is None:
        import boto3
        session = boto3.session.Session(region_name=region)
    try:
        api = api or _queues.GenesysApi(session, deployment, params["genesys"]["region"])
        queues_step(api, session, deployment, args.apply, out)
        presence_step(api, params["frontdoor"].get("agent_email"), args.apply, args.presence, out)
    except urllib.error.HTTPError as exc:
        out(f"genesys: a call failed (HTTP {exc.code}); check module 12's OAuth client")
        return EXIT_FINDINGS
    # 4. The bridge, so the first question isn't the slow one.
    warmup_step(session, deployment, args.apply, out)
    # 5. Where the demo starts.
    script = REPO_ROOT / "journey" / pack / "demo-script.md"
    if script.exists():
        heading, line = first_step(script)
        out(f"demo script ({rel(script)}): {heading}")
        if line:
            out(f"  {line}")
    else:
        out(f"demo script: {rel(script)} not found")
    return EXIT_OK
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--params", type=Path, required=True, help="parameters file, for example params/<d>.yaml")
    parser.add_argument("--apply", action="store_true", help="delete the records, disconnect, set the presence")
    parser.add_argument("--expect-records", type=int, help="with --apply: the record count the dry run showed")
    parser.add_argument("--presence", choices=sorted(SYSTEM_PRESENCE), default="available",
                        help="with --apply: the demo agent's presence (default available)")
    return run(parser.parse_args(argv))
if __name__ == "__main__":
    sys.exit(main())
