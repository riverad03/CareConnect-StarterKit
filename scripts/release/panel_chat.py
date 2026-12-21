#!/usr/bin/env python3
"""One scripted patient chat for the review panel's smoke test (scripts/release/e_investigation.py, area panel).
A synthetic corpus patient (documents.yaml: p1 ... p5) asks the pack's procedure question through module 01's web messaging
deployment, as messaging_evals.py does: module 01 verifies them, module 03's AVA asks module 04, and a pending review hands the
chat to the review queue. The patient asks ONCE: the question is sent as the opening message and never repeated, so reaching the
check proves module 01 passed the intent and procedure ID to the AVA, which acted on them (the ask-once check). The chat is left OPEN for the caller, which closes it. Prints one JSON line of IDs and booleans only:
{"conversation_id", "verified", "handed_off", "handoff_category"}. Never prints what was said.
With --hold the patient only says hello and stays: the chat is held open with the inbound flow (and its AVA) still on it, as it is before the
AVA has asked module 04 anything. It prints {"conversation_id"} once the chat exists, then waits until a line arrives on stdin (or --hold-seconds
pass), then closes the guest session. The caller (e_investigation.py, check PN16) uses it to try module 04's own transfer to the review queue on a
chat the AVA could not have moved itself.
    uv run --with websockets --with boto3 --with pyyaml python scripts/release/panel_chat.py --deployment sandbox --region us-east-1 --genesys-region us-west-2 --who p4
"""
from __future__ import annotations
import argparse
import asyncio
import importlib.util
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "scripts"), str(REPO / "scripts" / "release")]
from _common import load_yaml  # noqa: E402
CHAT_TIMEOUT = 300
def _messaging_evals():
    spec = importlib.util.spec_from_file_location("messaging_evals", REPO / "scripts" / "release" / "messaging_evals.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["messaging_evals"] = module
    spec.loader.exec_module(module)
    return module
async def hold(me, box, started: datetime, seconds: int) -> int:
    """Hello, then stay on the line until the caller writes a line to stdin."""
    async with me.Guest(box.genesys_domain(), box.m01["web_deployment_id"]) as guest:
        await guest.say("Hello")
        await guest.turn(0, timeout=30)                                # the flow answers: it is on the chat now
        conversation = await asyncio.get_running_loop().run_in_executor(None, box.conversation_since, started)
        print(json.dumps({"conversation_id": (conversation or {}).get("id", "")}), flush=True)
        if not conversation:
            return 1
        try:
            await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(None, sys.stdin.readline), timeout=seconds)
        except asyncio.TimeoutError:
            pass
    return 0
def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--genesys-region", required=True)
    parser.add_argument("--who", required=True, help="a corpus patient key from documents.yaml (p1 ... p5)")
    parser.add_argument("--pack", default="careconnect-health")
    parser.add_argument("--hold", action="store_true", help="say hello and hold the chat open (see above)")
    parser.add_argument("--hold-seconds", type=int, default=300, help="with --hold: give up waiting for the caller after this long")
    args = parser.parse_args(argv)
    import boto3
    me = _messaging_evals()
    pack = REPO / "journey" / args.pack
    step1, step3 = load_yaml(pack / "steps" / "1-front-door.yaml"), load_yaml(pack / "steps" / "3-multi-agent.yaml")
    patient_id = load_yaml(pack / "data" / "documents" / "documents.yaml")["patients"][args.who]
    patient = {p.patient_id: p for p in me.load_patients(pack, None, date.today())}[patient_id]
    criterion = step3["investigation"]["criteria"][0]
    question = next(p for p in step3["procedures"] if p["id"] == criterion["procedure_id"])["samples"][0]
    intent = step3["ava"]["intents"][0]
    label = {i["id"]: i["label"] for i in step1["intents"]}.get(intent, "")
    box = me.Sandbox(boto3.session.Session(region_name=args.region), args.deployment, args.genesys_region)
    started = datetime.now(timezone.utc) - timedelta(seconds=3)
    if args.hold:
        return asyncio.run(hold(me, box, started, args.hold_seconds))
    asyncio.run(asyncio.wait_for(me.run_conversation(box.genesys_domain(), box.m01["web_deployment_id"], patient, question, [],      # no second ask
                                                    me.prompt_fragments(step1["prompts"]), label, None), timeout=CHAT_TIMEOUT))
    time.sleep(10)                                     # let analytics catch up
    conversation = box.conversation_since(started)
    if not conversation:
        print(json.dumps({"conversation_id": "", "verified": False, "handed_off": False, "handoff_category": ""}))
        return 1
    verified, handed_off, category = me.observe(conversation)
    for _ in range(12):                                # the AVA's handoff can land a few seconds after its last message
        if handed_off:
            break
        time.sleep(5)
        verified, handed_off, category = me.observe(box.conversation(conversation["id"]))
    print(json.dumps({"conversation_id": conversation["id"], "verified": verified, "handed_off": handed_off, "handoff_category": category}))
    return 0
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
