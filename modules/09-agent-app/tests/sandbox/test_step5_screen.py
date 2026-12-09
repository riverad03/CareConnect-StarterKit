"""Sandbox test, step 5 screen (evals E5, E12): the agent app gets the call live, and strangers get nothing.

Opt-in. Needs modules 12, 08, 01, 06, 07 and 09 deployed with the same
deployment name, and the agent in module 09's Genesys Cloud group.

    export CARECONNECT_SANDBOX=1 AWS_REGION=<region>
    pytest tests/sandbox -m sandbox -s

While the test waits (CARECONNECT_CALL_WAIT_MINUTES, default 15): go On Queue,
call the demo number and answer. In the workspace, open "CareConnect assist"
on the call and sign in. As the caller say "I ran out of my lisinopril and my
ankles are swollen", reply as the agent, then hang up and keep the panel open
until the summary shows.

Checks, from module 09's logs: a subscription for the call; pushed utterances,
at least one suggestions update and a summary; E12: module 07's AssistSuggested
(its suggest log) to module 09's push for the same set, p95 <= 500 ms. Also: a
subscribe with a made-up token is refused. Prints counts, IDs and timings only.
Your look at the panel is the screen check.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.sandbox,
    pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 to run against a sandbox"),
]

INFRA = Path(__file__).resolve().parents[2] / "infra"
REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
E12_PUSH_P95_MS = 500


def records(logs, group: str, since_ms: int, event: str) -> list[dict]:
    pages = logs.get_paginator("filter_log_events").paginate(
        logGroupName=group, startTime=since_ms, filterPattern=f'{{ $.event = "{event}" }}')
    found = []
    for page in pages:
        for e in page.get("events", []):
            r = json.loads(e["message"][e["message"].index("{"):])
            r["_ts"] = e["timestamp"]
            found.append(r)
    return found


def outputs() -> dict:
    out = subprocess.run(["terraform", f"-chdir={INFRA}", "output", "-json"], capture_output=True, text=True, check=True).stdout
    return {k: v["value"] for k, v in json.loads(out).items()}


def test_subscribe_with_a_made_up_token_is_refused():
    """Talk to the WebSocket directly (stdlib only) with a token Genesys Cloud never issued."""
    import base64
    import socket
    import ssl
    import struct
    from urllib.parse import urlparse

    url = urlparse(outputs()["websocket_url"])
    raw = socket.create_connection((url.hostname, 443), timeout=10)
    conn = ssl.create_default_context().wrap_socket(raw, server_hostname=url.hostname)
    key = base64.b64encode(os.urandom(16)).decode()
    conn.sendall((f"GET {url.path} HTTP/1.1\r\nHost: {url.hostname}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    assert b" 101 " in conn.recv(4096).split(b"\r\n", 1)[0]
    body = json.dumps({"action": "subscribe", "conversation_id": str(uuid.uuid4()),
                       "token": "-".join(["made", "up", "for", "this", "test", uuid.uuid4().hex])}).encode()
    mask = os.urandom(4)
    conn.sendall(bytes([0x81, 0x80 | 126]) + struct.pack(">H", len(body)) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(body)))
    frame = conn.recv(4096)
    length = frame[1] & 0x7F
    payload = frame[4:4 + struct.unpack(">H", frame[2:4])[0]] if length == 126 else frame[2:2 + length]
    print("reply:", payload.decode())
    assert json.loads(payload) == {"type": "error", "code": "unauthorized"}
    conn.close()


def test_call_reaches_the_screen():
    import boto3

    o = outputs()
    deployment = o["socket_function_name"].removeprefix("careconnect-").removesuffix("-09-socket")
    logs = boto3.client("logs", region_name=REGION)
    socket_group, push_group = f"/aws/lambda/{o['socket_function_name']}", f"/aws/lambda/{o['push_function_name']}"
    suggest_group = f"/aws/lambda/careconnect-{deployment}-07-suggest"
    started_ms = int(time.time() * 1000)

    print(f"\nOpen the call in the workspace, open 'CareConnect assist', sign in, speak, hang up. App: {o['app_url']}")
    deadline = time.time() + float(os.environ.get("CARECONNECT_CALL_WAIT_MINUTES", "15")) * 60
    summaries = []
    while time.time() < deadline and not summaries:
        time.sleep(15)
        summaries = [r for r in records(logs, push_group, started_ms, "push") if r.get("message_type") == "summary"]
    assert summaries, "no summary pushed: was the panel open and signed in? Check the socket function's subscribe records"
    conv = summaries[-1]["conversation_id"]

    subs = [r for r in records(logs, socket_group, started_ms, "subscribe") if r.get("conversation_id") == conv]
    print("subscribe outcomes:", sorted({r["outcome"] for r in subs}))
    assert any(r["outcome"] == "subscribed" for r in subs)

    pushes = [r for r in records(logs, push_group, started_ms, "push") if r.get("conversation_id") == conv and r["outcome"] == "sent"]
    kinds = {}
    for r in pushes:
        kinds[r["message_type"]] = kinds.get(r["message_type"], 0) + 1
    print("pushed:", kinds)
    assert kinds.get("utterance", 0) >= 2 and kinds.get("suggestions", 0) >= 1 and kinds.get("summary", 0) >= 1

    suggested = {r["set_id"]: r["_ts"] for r in records(logs, suggest_group, started_ms, "suggest")
                 if r.get("conversation_id") == conv and r.get("outcome") == "suggested"}
    lat = sorted(r["_ts"] - suggested[r["set_id"]] for r in pushes if r.get("message_type") == "suggestions" and r.get("set_id") in suggested)
    assert lat, "couldn't match pushed suggestions to module 07's records"
    p95 = lat[min(len(lat) - 1, int(len(lat) * 0.95))]
    print(f"E12 AssistSuggested -> pushed: p50 {lat[len(lat) // 2]} ms, p95 {p95} ms (n={len(lat)})")
    assert p95 <= E12_PUSH_P95_MS
