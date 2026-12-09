"""Lambda entry point behind API Gateway: the open messaging demo inbox.

Open messaging is the demo stand-in for a patient's messaging app. Genesys
Cloud POSTs every outbound open message to this webhook; the inbox page shows
the last day of messages.

    POST /webhook          from Genesys Cloud. Checked, in order:
                             1. X-Hub-Signature-256 = "sha256=" + base64(HMAC-SHA256(raw body, signature token))
                             2. genesys-organization-id is this deployment's org
                             3. the body matches schemas/inbox_message.schema.json
                           Stored: text, time and conversation ID, for 24 hours (DynamoDB TTL, KMS key).
    GET  /inbox            a small HTML page (no data in it)
    GET  /inbox/messages   the stored messages, only with the x-careconnect-key header

Both secrets come from Secrets Manager at runtime. Nothing here logs message text.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, validate

from .planner import schema

logs.register_safe_fields("route", "messages")
logs.set_context(module="10-proactive-engagement")

KEY_HEADER = "x-careconnect-key"
RETENTION_SECONDS = 86400
PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>CareConnect demo inbox</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{font-family:system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem}
.msg{border:1px solid #ccc;border-radius:.5rem;padding:.75rem;margin:.5rem 0}.t{color:#666;font-size:.85rem}</style></head>
<body><h1>CareConnect demo inbox</h1>
<p>Demo stand-in for a patient's messaging app. Messages from the last 24 hours. Synthetic data only.</p>
<form id="f"><label>Inbox key <input id="k" type="password" autocomplete="off" required></label> <button>Show messages</button></form>
<div id="m"></div>
<script>
document.getElementById('f').onsubmit = async (e) => {
  e.preventDefault();
  const r = await fetch('inbox/messages', {headers: {'x-careconnect-key': document.getElementById('k').value}});
  const box = document.getElementById('m'); box.textContent = '';
  if (!r.ok) { box.textContent = 'Not authorized.'; return; }
  for (const m of (await r.json()).messages) {
    const d = document.createElement('div'); d.className = 'msg';
    const t = document.createElement('div'); t.className = 't'; t.textContent = m.received_at;
    const p = document.createElement('div'); p.textContent = m.text;
    d.append(t, p); box.append(d);
  }
};
</script></body></html>"""


@dataclass
class Runtime:
    table: str
    dynamodb: Any
    org_id: str
    inbox_address: str
    signature_token: Callable[[], str]
    page_key: Callable[[], str]
    now: Callable[[], float] = time.time


def _secret_reader(arn: str) -> Callable[[], str]:
    cache: dict[str, Any] = {"value": None, "at": 0.0}

    def read() -> str:
        if cache["value"] is None or time.monotonic() - cache["at"] > 300:
            import boto3

            cache.update(value=boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"], at=time.monotonic())
        return cache["value"]

    return read


@lru_cache(maxsize=1)
def _runtime() -> Runtime:
    import boto3

    cfg = json.loads(config.get("INBOX_CONFIG"))
    return Runtime(table=config.get("REMINDERS_TABLE"), dynamodb=boto3.client("dynamodb"), org_id=cfg["genesys_org_id"],
                   inbox_address=cfg["inbox_address"], signature_token=_secret_reader(cfg["signature_secret_arn"]),
                   page_key=_secret_reader(cfg["page_key_secret_arn"]))


def _response(status: int, body: Any, content_type: str = "application/json") -> dict:
    text = body if isinstance(body, str) else json.dumps(body)
    return {"statusCode": status, "headers": {"Content-Type": content_type, "Cache-Control": "no-store"}, "body": text}


def signature_ok(raw: bytes, header: str, token: str) -> bool:
    expected = "sha256=" + base64.b64encode(hmac.new(token.encode(), raw, hashlib.sha256).digest()).decode()
    return bool(header) and hmac.compare_digest(expected.encode(), header.encode())


def _webhook(event: dict, headers: dict, rt: Runtime) -> dict:
    raw = event.get("body") or ""
    raw_bytes = base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode("utf-8")
    if not signature_ok(raw_bytes, headers.get("x-hub-signature-256", ""), rt.signature_token()):
        logs.warning("inbox_webhook", outcome="unauthorized", reason_code="bad_signature")
        return _response(401, {"error": "unauthorized"})
    if headers.get("genesys-organization-id") != rt.org_id:
        logs.warning("inbox_webhook", outcome="unauthorized", reason_code="wrong_org")
        return _response(401, {"error": "unauthorized"})
    try:
        message = json.loads(raw_bytes)
        validate(schema("inbox_message"), message)
    except (ValueError, InvalidInput) as exc:
        # Genesys also posts receipts and other events; only outbound texts are kept.
        logs.info("inbox_webhook", outcome="ignored", error_type=type(exc).__name__)
        return _response(200, {})
    now = rt.now()
    # Genesys Cloud re-sends a webhook it didn't see acknowledged quickly enough
    # (seen in the sandbox: a cold start took longer than its timeout). Keep each
    # message ID once; a repeat is acknowledged and dropped.
    if message.get("id"):
        try:
            rt.dynamodb.put_item(TableName=rt.table, ConditionExpression="attribute_not_exists(pk)", Item={
                "pk": {"S": f"INBOX#MSG#{message['id']}"}, "sk": {"S": "MSG"},
                "expires_at": {"N": str(int(now) + RETENTION_SECONDS)}})
        except rt.dynamodb.exceptions.ConditionalCheckFailedException:
            logs.info("inbox_webhook", outcome="duplicate", conversation_id=message["conversationId"])
            return _response(200, {})
    rt.dynamodb.put_item(TableName=rt.table, Item={
        "pk": {"S": f"INBOX#{rt.inbox_address}"},
        "sk": {"S": f"{now:015.3f}#{message.get('id') or message['conversationId']}"},
        "text": {"S": message["text"]}, "conversation_id": {"S": message["conversationId"]},
        "received_at": {"S": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))},
        "expires_at": {"N": str(int(now) + RETENTION_SECONDS)},
    })
    logs.info("inbox_webhook", outcome="stored", conversation_id=message["conversationId"])
    return _response(200, {})


def _messages(headers: dict, rt: Runtime) -> dict:
    supplied = headers.get(KEY_HEADER, "")
    if not supplied or not hmac.compare_digest(supplied.encode(), rt.page_key().encode()):
        logs.warning("inbox_page", outcome="unauthorized")
        return _response(401, {"error": "unauthorized"})
    now = int(rt.now())
    items = rt.dynamodb.query(
        TableName=rt.table, KeyConditionExpression="pk = :pk", ScanIndexForward=False, Limit=50,
        ExpressionAttributeValues={":pk": {"S": f"INBOX#{rt.inbox_address}"}},
    ).get("Items", [])
    messages = [{"received_at": i["received_at"]["S"], "text": i["text"]["S"]}
                for i in items if int(i["expires_at"]["N"]) > now]
    logs.info("inbox_page", outcome="ok", messages=len(messages))
    return _response(200, {"messages": messages})


def process(event: dict, rt: Runtime) -> dict:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    route = event.get("routeKey", "")
    if route == "POST /webhook":
        return _webhook(event, headers, rt)
    if route == "GET /inbox":
        return _response(200, PAGE, "text/html; charset=utf-8")
    if route == "GET /inbox/messages":
        return _messages(headers, rt)
    return _response(404, {"error": "not found"})


def handler(event: Any, context: Any = None) -> dict:
    return process(event, _runtime())
