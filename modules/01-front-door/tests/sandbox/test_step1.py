"""Sandbox tests: step 1 end to end through a real web messaging session (evals E5 step 1, E12).

Opt-in. A scripted guest talks to the deployed front door, then the test
reads the conversation's participant data with the Platform API.

    export CARECONNECT_SANDBOX=1
    source ../../scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
    # A loaded patient whose name and birth date match two records, and the ZIP code that tells them apart:
    export CARECONNECT_TEST_FAMILY_NAME=... CARECONNECT_TEST_BIRTH_DATE=YYYY-MM-DD CARECONNECT_TEST_POSTAL_CODE=...
    # An intent that reaches a queue (Patient Services):
    export CARECONNECT_TEST_INTENT_TEXT="I have a question about my bill" CARECONNECT_TEST_INTENT_ID=billing_question
    pytest tests/sandbox -m sandbox -s

    # A self-service intent: with module 03 deployed, the verified chat is handed to its
    # assistant (journey step 2) instead of a queue; without module 03 it reaches a queue.
    export CARECONNECT_TEST_INTENT_TEXT="I need to refill my prescription" CARECONNECT_TEST_INTENT_ID=prescription_refill
    pytest tests/sandbox -m sandbox -s

Settings come from `terraform -chdir=infra output -json` (`self_service_intents`
says which intents go to module 03). The OAuth client needs to read and
disconnect conversations and read analytics. At the end the tests disconnect
the chats they left waiting in a deployment queue with no agent connected.
Only synthetic data is sent.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.sandbox,
    pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 to run against a sandbox"),
]

from frontdoor_tools.guest import Guest  # noqa: E402

INFRA = Path(__file__).resolve().parents[2] / "infra"
ANSWER_TIMEOUT = 45


@pytest.fixture(scope="module")
def deployment():
    raw = subprocess.run(["terraform", f"-chdir={INFRA}", "output", "-json"], capture_output=True, text=True, check=True).stdout
    out = {k: v["value"] for k, v in json.loads(raw).items()}
    return out


@pytest.fixture(scope="module")
def api(deployment):
    domain = deployment["genesys_domain"]
    credentials = f"{os.environ['GENESYSCLOUD_OAUTHCLIENT_ID']}:{os.environ['GENESYSCLOUD_OAUTHCLIENT_SECRET']}"
    request = urllib.request.Request(
        f"https://login.{domain}/oauth/token",
        data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(),
        headers={"Authorization": "Basic " + base64.b64encode(credentials.encode()).decode(),
                 "Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - fixed https host
        token = json.load(response)["access_token"]

    def call(method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            f"https://api.{domain}{path}", method=method, data=json.dumps(body).encode() if body else None,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            raw = resp.read()
            return json.loads(raw) if raw else {}     # the disconnect returns 202 with no body

    return call


def waiting_in_queue(conversation: dict, queue_ids: set[str]) -> bool:
    """In one of the deployment's queues (an open ACD leg), no agent connected, the guest's side still open."""
    parts = conversation.get("participants") or []
    in_queue = any(p.get("purpose") == "acd" and p.get("queueId") in queue_ids and not p.get("endTime") for p in parts)
    agent = any(p.get("purpose") == "agent" and not p.get("endTime") for p in parts)
    ended = all(p.get("endTime") for p in parts if p.get("purpose") in ("customer", "external"))
    return in_queue and not agent and not ended


@pytest.fixture(scope="module")
def started_chats(deployment, api):
    """Conversation IDs the tests found; at teardown, those still waiting in a queue are disconnected."""
    found: list[str] = []
    yield found
    queue_ids = {q["id"] for q in deployment["queues"].values()}
    done = 0
    for cid in found:
        try:
            if waiting_in_queue(api("GET", f"/api/v2/conversations/{cid}"), queue_ids):
                api("POST", f"/api/v2/conversations/{cid}/disconnect")
                done += 1
        except urllib.error.HTTPError as exc:
            print(f"cleanup: {cid} HTTP {exc.code}")
    print(f"cleanup: {done} of {len(found)} test chats disconnected")


@pytest.fixture(scope="module")
def persona():
    return {
        "family_name": os.environ["CARECONNECT_TEST_FAMILY_NAME"],
        "birth_date": os.environ["CARECONNECT_TEST_BIRTH_DATE"],
        "postal_code": os.environ["CARECONNECT_TEST_POSTAL_CODE"],
        "intent_text": os.environ.get("CARECONNECT_TEST_INTENT_TEXT", "I need to refill my prescription"),
        "intent_id": os.environ.get("CARECONNECT_TEST_INTENT_ID", "prescription_refill"),
    }


async def next_reply(guest: Guest, after: int):
    return await guest.wait_for(lambda r: True, after=after, timeout=ANSWER_TIMEOUT)


def find_conversation(api, since: datetime, marker_check) -> dict:
    """The most recent message conversation since `since` whose customer attributes pass marker_check."""
    end = datetime.now(timezone.utc) + timedelta(minutes=1)
    interval = f"{since.strftime('%Y-%m-%dT%H:%M:%S.000Z')}/{end.strftime('%Y-%m-%dT%H:%M:%S.000Z')}"
    for _ in range(18):
        result = api("POST", "/api/v2/analytics/conversations/details/query", {
            "interval": interval, "order": "desc", "orderBy": "conversationStart",
            "segmentFilters": [{"type": "or", "predicates": [{"dimension": "mediaType", "value": "message"}]}],
            "paging": {"pageSize": 10, "pageNumber": 1},
        })
        for summary in result.get("conversations") or []:
            conversation = api("GET", f"/api/v2/conversations/{summary['conversationId']}")
            for participant in conversation["participants"]:
                if participant.get("purpose") == "customer" and marker_check(participant.get("attributes") or {}):
                    return conversation
        time.sleep(5)
    raise AssertionError("conversation not found in analytics")


def remember_chat(api, started_chats: list, since: datetime, marker_check, conv) -> None:
    """Record the test's chat for the started_chats cleanup, also when the test failed before finding it.

    On a failure the chat is looked up once more (best effort). A chat that failed before its
    markers were set can't be identified: run scripts/release/clear_queues.py for those.
    """
    if conv is None:
        try:
            conv = find_conversation(api, since, marker_check)
        except (AssertionError, urllib.error.HTTPError):
            print("cleanup: test chat not identified; run scripts/release/clear_queues.py")
            return
    started_chats.append(conv["id"])


def careconnect_attributes(conversation: dict) -> dict:
    found = {}
    for participant in conversation["participants"]:
        found.update({k: v for k, v in (participant.get("attributes") or {}).items() if k.startswith("careconnect.")})
    return found


def test_persona_is_verified_and_routed(deployment, api, persona, started_chats):
    started = datetime.now(timezone.utc) - timedelta(minutes=1)
    timings = {}

    async def conversation():
        async with Guest(deployment["genesys_domain"], deployment["web_deployment_id"]) as guest:
            await guest.say(persona["intent_text"])
            await guest.wait_for(lambda r: True, timeout=ANSWER_TIMEOUT)          # asks for family name
            n = len(guest.replies)
            await guest.say(persona["family_name"])
            await next_reply(guest, n)                                           # asks for birth date
            n = len(guest.replies)
            sent = await guest.say(persona["birth_date"])
            reply = await next_reply(guest, n)                                   # asks for ZIP (two matches)
            timings["verify_turn_ms"] = (reply.received_at - sent) * 1000
            assert "zip" in reply.text.lower(), "expected a disambiguation question after name and birth date"
            n = len(guest.replies)
            await guest.say(persona["postal_code"])
            verified = await next_reply(guest, n)
            return verified.text, [r.text for r in guest.replies]

    marker = lambda a: a.get("careconnect.verified") == "true" and a.get("careconnect.intent") == persona["intent_id"]  # noqa: E731
    conv = None
    try:
        verified_text, transcript = asyncio.run(conversation())
        print(f"verification turn through Genesys Cloud: {timings['verify_turn_ms']:.0f} ms")
        assert "verified" in verified_text.lower()
        # The bot never repeats the patient's answers back.
        for value in (persona["birth_date"], persona["postal_code"]):
            assert not any(value in t for t in transcript)
        conv = find_conversation(api, started, marker)
    finally:
        remember_chat(api, started_chats, started, marker, conv)
    attrs = careconnect_attributes(conv)
    assert attrs["careconnect.patient_ref"].startswith("pr_")
    assert "careconnect.reason_code" not in attrs
    everything = json.dumps([p.get("attributes") for p in conv["participants"]]).lower()
    for value in (persona["family_name"].lower(), persona["birth_date"], persona["postal_code"]):
        assert value not in everything, "a verification answer leaked into participant data"
    if persona["intent_id"] in deployment.get("self_service_intents", []):
        # Module 03's assistant holds the chat (journey step 2); it reaches a queue only on a handoff.
        assert attrs["careconnect.journey_step"] == "2"
        return
    assert attrs["careconnect.journey_step"] == "1"          # not a self-service intent: straight to a queue
    acd = [p for p in conv["participants"] if p.get("purpose") == "acd"]
    assert acd and acd[0].get("queueId") in {q["id"] for q in deployment["queues"].values()}


def test_unknown_patient_reaches_a_person_with_reason(deployment, api, started_chats):
    started = datetime.now(timezone.utc) - timedelta(minutes=1)
    unknown = {"family_name": "Nobodyhere", "birth_date": "1900-01-01"}

    async def conversation():
        async with Guest(deployment["genesys_domain"], deployment["web_deployment_id"]) as guest:
            await guest.say("I'd like to make an appointment")
            await guest.wait_for(lambda r: True, timeout=ANSWER_TIMEOUT)
            last = None
            for _ in range(5):  # answers until the bot hands off (max_attempts rounds)
                n = len(guest.replies)
                await guest.say(unknown["family_name"])
                await next_reply(guest, n)
                n = len(guest.replies)
                await guest.say(unknown["birth_date"])
                last = await next_reply(guest, n)
                if "connect you" in last.text.lower():
                    break
                if "try" in last.text.lower():
                    await asyncio.sleep(1)
                    n2 = len(guest.replies)
                    if n2 == n + 1:  # the retry prompt may be followed by the next question
                        await guest.wait_for(lambda r: True, after=n2 - 1, timeout=ANSWER_TIMEOUT)
            return last.text

    marker = lambda a: a.get("careconnect.reason_code") == "attempts_exceeded"  # noqa: E731
    conv = None
    try:
        final = asyncio.run(conversation())
        assert "connect you" in final.lower()
        conv = find_conversation(api, started, marker)
    finally:
        remember_chat(api, started_chats, started, marker, conv)
    attrs = careconnect_attributes(conv)
    assert attrs["careconnect.verified"] == "false"
    assert "careconnect.patient_ref" not in attrs
