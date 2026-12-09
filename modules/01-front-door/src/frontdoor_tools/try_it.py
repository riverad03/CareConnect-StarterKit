"""Try module 01 on its own: open a web messaging guest session and say one line to the front door.

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m frontdoor_tools.try_it --deployment <d> --region <aws-region> --genesys-region <genesys-region> \\
        [--text "Hello"] [--wait 20]

It reads the web messaging deployment ID from module 01's SSM outputs
(/careconnect/<d>/01-front-door/web_deployment_id), opens a guest session the
way the Messenger does, sends --text, and waits up to --wait seconds for the bot.
Prints the number of bot replies and whether quick replies arrived, never the reply text.
Send only synthetic text. The session is left for the bot flow to end; nothing
is created in Genesys Cloud beyond that one web messaging conversation.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any, Callable, Optional

from careconnect_lib.genesys import DOMAINS

MODULE = "01-front-door"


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


async def converse(guest_factory: Callable[[str, str], Any], domain: str, deployment_id: str,
                   text: str, wait: float) -> tuple[int, bool]:
    """(bot replies, quick replies seen) after sending text once the session is open."""
    async with guest_factory(domain, deployment_id) as guest:
        before = len(guest.replies)
        await guest.say(text)
        try:
            await guest.wait_for(lambda reply: True, timeout=wait, after=before)
            await asyncio.sleep(2)   # the bot often sends a prompt and quick replies as separate messages
        except TimeoutError:
            pass
        replies = guest.replies[before:]
        return len(replies), any(reply.quick_replies for reply in replies)


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print,
        guest_factory: Optional[Callable[[str, str], Any]] = None) -> int:
    domain = DOMAINS.get(args.genesys_region)
    if not domain:
        out(f"unknown Genesys Cloud region '{args.genesys_region}' (one of: {', '.join(sorted(DOMAINS))})")
        return 1
    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    deployment_id = outputs(session, args.deployment, MODULE).get("web_deployment_id")
    if not deployment_id:
        out(f"module 01 isn't deployed for {args.deployment} (missing output web_deployment_id): "
            f"run scripts/try.py {MODULE}")
        return 2
    if guest_factory is None:
        from frontdoor_tools.guest import Guest

        guest_factory = Guest

    out(f"web messaging deployment: {deployment_id}")
    try:
        count, quick = asyncio.run(converse(guest_factory, domain, deployment_id, args.text, args.wait))
    except Exception as exc:  # noqa: BLE001 - couldn't open the session (network or websockets error); type only
        out(f"couldn't open a guest session ({type(exc).__name__}); check the deployment is active and the region")
        return 1
    out(f"bot replies: {count}; quick replies: {'yes' if quick else 'no'}")
    return 0 if count else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the module's outputs are in")
    parser.add_argument("--genesys-region", required=True, help="Genesys Cloud region of the org, for example us-west-2")
    parser.add_argument("--text", default="Hello", help="what the guest types (synthetic text only)")
    parser.add_argument("--wait", type=float, default=20, help="seconds to wait for the bot's reply")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
