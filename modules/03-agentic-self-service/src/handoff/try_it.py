"""Try module 03 with module 01's front door: chat through web messaging until the AVA takes over.

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m handoff.try_it --deployment <d> --region <aws-region> --genesys-region <genesys-region> \\
        --script <path> [--wait 30]

--script is a JSON file holding a list of lines for the guest to type: an
opening, then the front door's verification answers for a synthetic patient
in your data, then what to ask the AVA. scripts/try.py writes one from the
scenario pack to .build/try-script.json (git-ignored). The driver never prints
the file or any reply.

The channel is the lesson. The driver reads module 01's web messaging
deployment ID and inbound message flow ID from SSM
(/careconnect/<d>/01-front-door/web_deployment_id and inbound_flow_id;
driver-only reads, the module's Terraform doesn't use them), opens a guest
session the way the Messenger does, and sends each line after the bot's next
reply. Then it finds the web messaging conversation that started with the
session in module 01's inbound message flow, the flow that deployment routes
to (an analytics query), and reads careconnect.journey_step from it with
module 12's OAuth client: "2" means module 01 handed the conversation to the
AVA. Prints the conversation ID, the number of turns answered and whether the
AVA was reached.

If someone else chats on the same deployment in the same seconds, the driver
may read that conversation instead: it prints the ID it used, and how many
started during the session when there was more than one, so you can check.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from careconnect_lib.genesys import DOMAINS, GenesysClient, GenesysError

FRONTDOOR = "01-front-door"
GOVERNANCE = "12-governance"
JOURNEY_STEP = "careconnect.journey_step"
AVA_STEP = "2"     # module 01 sets it when it hands the conversation to the AVA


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


def read_script(path: str) -> Optional[list[str]]:
    """The guest's lines, or None if the file isn't a non-empty JSON list of strings."""
    try:
        lines = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(lines, list) or not lines or not all(isinstance(line, str) and line for line in lines):
        return None
    return lines


async def converse(guest_factory: Callable[[str, str], Any], domain: str, deployment_id: str,
                   lines: list[str], wait: float) -> int:
    """Send each line after the bot's reply to the one before. Returns the number of lines the bot answered."""
    answered = 0
    async with guest_factory(domain, deployment_id) as guest:
        for line in lines:
            before = len(guest.replies)
            await guest.say(line)
            try:
                await guest.wait_for(lambda reply: True, timeout=wait, after=before)
            except TimeoutError:
                break
            answered += 1
            await asyncio.sleep(2)   # the bot often sends a prompt and quick replies as separate messages
    return answered


def find_conversations(genesys: Any, since: datetime, flow_id: str, sleep: Callable[[float], None],
                       tries: int = 12) -> list[str]:
    """Web messaging conversations in module 01's inbound message flow that started at or after `since`,
    earliest first (analytics can take a minute)."""
    end = datetime.now(timezone.utc) + timedelta(minutes=1)
    body = {"interval": f"{since.strftime('%Y-%m-%dT%H:%M:%S.000Z')}/{end.strftime('%Y-%m-%dT%H:%M:%S.000Z')}",
            "order": "asc", "orderBy": "conversationStart",
            # One segment in this deployment's flow: other channels and other flows in the org don't match.
            "segmentFilters": [{"type": "and", "predicates": [
                {"dimension": "mediaType", "value": "message"},
                {"dimension": "messageType", "value": "webmessaging"},
                {"dimension": "flowId", "value": flow_id}]}],
            "paging": {"pageSize": 25, "pageNumber": 1}}
    for attempt in range(tries):
        result = genesys.post("/api/v2/analytics/conversations/details/query", body, operation="query_conversations") or {}
        found = [summary["conversationId"] for summary in result.get("conversations") or []
                 if datetime.fromisoformat(summary["conversationStart"].replace("Z", "+00:00")) >= since]
        if found:
            return found
        if attempt < tries - 1:
            sleep(5)
    return []


def _secret_reader(session: Any) -> Callable[[str], tuple[str, str]]:
    def read(secret_arn: str) -> tuple[str, str]:
        value = json.loads(session.client("secretsmanager").get_secret_value(SecretId=secret_arn)["SecretString"])
        return value["client_id"], value["client_secret"]
    return read


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print,
        guest_factory: Optional[Callable[[str, str], Any]] = None, genesys: Any = None,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        sleep: Callable[[float], None] = time.sleep) -> int:
    domain = DOMAINS.get(args.genesys_region)
    if not domain:
        out(f"unknown Genesys Cloud region '{args.genesys_region}' (one of: {', '.join(sorted(DOMAINS))})")
        return 1
    lines = read_script(args.script)
    if lines is None:
        out("--script must be a JSON file holding a non-empty list of lines (synthetic only)")
        return 1
    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    frontdoor = outputs(session, args.deployment, FRONTDOOR)
    deployment_id, flow_id = frontdoor.get("web_deployment_id"), frontdoor.get("inbound_flow_id")
    if not deployment_id or not flow_id:
        out(f"module 01 isn't deployed for {args.deployment} (missing output web_deployment_id or inbound_flow_id): "
            "run scripts/try.py 03-agentic-self-service")
        return 2
    secret_arn = args.genesys_secret_arn or outputs(session, args.deployment, GOVERNANCE).get("genesys_secret_arn")
    if not secret_arn:
        out(f"module 12 isn't deployed for {args.deployment} (missing output genesys_secret_arn): "
            "deploy it or pass --genesys-secret-arn")
        return 2
    if guest_factory is None:
        from handoff.guest import Guest

        guest_factory = Guest
    if genesys is None:
        genesys = GenesysClient(args.genesys_region, secret_arn, credentials=_secret_reader(session))

    out(f"web messaging deployment: {deployment_id}")
    started = now().replace(microsecond=0) - timedelta(seconds=1)
    try:
        answered = asyncio.run(converse(guest_factory, domain, deployment_id, lines, args.wait))
    except Exception as exc:  # noqa: BLE001 - couldn't open the session (network or websockets error); type only
        out(f"couldn't open a guest session ({type(exc).__name__}); check the deployment is active and the region")
        return 1
    out(f"turns answered: {answered} of {len(lines)}")
    try:
        found = find_conversations(genesys, started, flow_id, sleep)
        if not found:
            out("couldn't find the conversation in analytics yet; try again in a minute")
            return 1
        conversation_id = found[0]
        if len(found) > 1:
            out(f"{len(found)} web messaging conversations started in module 01's flow during the session; "
                "reading the earliest")
        step = genesys.get_participant_attributes(conversation_id, [JOURNEY_STEP]).get(JOURNEY_STEP)
    except GenesysError as exc:   # status and operation only
        out(str(exc))
        return 1
    reached = step == AVA_STEP
    out(f"conversation {conversation_id}: AVA reached: {'yes' if reached else 'no'} (journey step {step or 'not set'})")
    return 0 if reached else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the modules' outputs are in")
    parser.add_argument("--genesys-region", required=True, help="Genesys Cloud region of the org, for example us-west-2")
    parser.add_argument("--script", required=True, help="JSON file with the guest's lines (synthetic only, never printed)")
    parser.add_argument("--wait", type=float, default=30, help="seconds to wait for each bot reply")
    parser.add_argument("--genesys-secret-arn", help="OAuth client secret; default: module 12's")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
