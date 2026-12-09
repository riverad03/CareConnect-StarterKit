"""Test chats left waiting in the deployment's CareConnect queues: find them and disconnect them.

Used by the messaging harnesses (each disconnects the chats it started) and by clear_queues.py
(crashed runs, before a hands-on call). Only conversations waiting in one of module 01's queues
with no agent connected are touched. Prints nothing; callers print IDs and counts only.
"""

from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _judge import REPO, ssm_outputs  # noqa: E402

Api = Callable[..., dict]
CUSTOMER_PURPOSES = ("customer", "external")


def queue_ids(session, deployment: str) -> dict[str, str]:
    """Scenario queue key -> Genesys Cloud queue ID, from module 01's published outputs."""
    raw = ssm_outputs(session, deployment, "01-front-door").get("queue_ids")
    if not raw:
        raise RuntimeError(f"module 01 (01-front-door) isn't deployed for deployment '{deployment}'")
    return json.loads(raw)


def waiting_in(conversation: dict, queues: set[str]) -> bool:
    """True if the conversation waits in one of `queues`: an open ACD participant on one of them,
    no agent connected, and the patient's side still open. An ended ACD leg doesn't count: the
    conversation has left that queue (moved to another queue, or back to a flow)."""
    parts = conversation.get("participants") or []
    in_queue = any(p.get("purpose") == "acd" and p.get("queueId") in queues and not p.get("endTime") for p in parts)
    agent = any(p.get("purpose") == "agent" and not p.get("endTime") for p in parts)
    ended = all(p.get("endTime") for p in parts if p.get("purpose") in CUSTOMER_PURPOSES)
    return in_queue and not agent and not ended


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def open_in_queues(api: Api, queues: Iterable[str], since: datetime) -> list[tuple[str, int]]:
    """(conversation ID, start in epoch ms) of conversations not ended since `since` that touched `queues`."""
    queues = list(queues)
    if not queues:
        return []
    end = datetime.now(timezone.utc) + timedelta(minutes=5)
    found, page = [], 1
    while True:
        res = api("POST", "/api/v2/analytics/conversations/details/query", {
            "interval": f"{_iso(since)}/{_iso(end)}",
            "conversationFilters": [{"type": "and", "predicates": [
                {"type": "dimension", "dimension": "conversationEnd", "operator": "notExists"}]}],
            "segmentFilters": [{"type": "or", "predicates": [
                {"type": "dimension", "dimension": "queueId", "value": q} for q in queues]}],
            "paging": {"pageSize": 100, "pageNumber": page},
        })
        convs = res.get("conversations") or []
        for c in convs:
            start = datetime.fromisoformat(c["conversationStart"].replace("Z", "+00:00"))
            found.append((c["conversationId"], int(start.timestamp() * 1000)))
        if len(convs) < 100:
            return found
        page += 1


def media_of(conversation: dict) -> str:
    kinds = ("calls", "messages", "chats", "emails", "callbacks")
    return ",".join(sorted({m for p in conversation.get("participants") or [] for m in kinds if p.get(m)}))


def disconnect(api: Api, conversation_ids: Iterable[str], queues: set[str], apply: bool = True) -> list[tuple[str, str]]:
    """Disconnect each conversation that is waiting in `queues`; (id, outcome) for each.

    outcome: disconnected (or would_disconnect without apply), skipped_agent, skipped_not_waiting, failed_<code>.
    """
    out = []
    for cid in dict.fromkeys(i for i in conversation_ids if i):
        try:
            conv = api("GET", f"/api/v2/conversations/{cid}")
        except urllib.error.HTTPError as exc:
            out.append((cid, f"failed_{exc.code}"))
            continue
        if not waiting_in(conv, queues):
            agent = any(p.get("purpose") == "agent" and not p.get("endTime") for p in conv.get("participants") or [])
            out.append((cid, "skipped_agent" if agent else "skipped_not_waiting"))
            continue
        if not apply:
            out.append((cid, "would_disconnect"))
            continue
        try:
            api("POST", f"/api/v2/conversations/{cid}/disconnect")
            out.append((cid, "disconnected"))
        except urllib.error.HTTPError as exc:
            out.append((cid, f"failed_{exc.code}"))
    return out


class GenesysApi:
    """api(method, path, body=None) -> dict for the deployment's Genesys Cloud org.

    The OAuth client comes from module 12's genesys_secret_arn (as messaging_evals.Sandbox does).
    An empty response body (the disconnect returns 202 with none) gives {}.
    """

    def __init__(self, session, deployment: str, genesys_region: str):
        sys.path.insert(0, str(REPO / "shared" / "python"))
        from careconnect_lib.genesys import DOMAINS  # noqa: PLC0415

        self.domain = DOMAINS[genesys_region]
        self.session = session
        self.deployment = deployment
        self._token: Optional[str] = None

    def _login(self) -> str:
        gov = ssm_outputs(self.session, self.deployment, "12-governance")
        cred = json.loads(self.session.client("secretsmanager").get_secret_value(SecretId=gov["genesys_secret_arn"])["SecretString"])
        req = urllib.request.Request(f"https://login.{self.domain}/oauth/token", data=b"grant_type=client_credentials", headers={
            "Authorization": "Basic " + base64.b64encode(f"{cred['client_id']}:{cred['client_secret']}".encode()).decode(),
            "Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - fixed https host
            return json.load(resp)["access_token"]

    def __call__(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        if self._token is None:
            self._token = self._login()
        req = urllib.request.Request(f"https://api.{self.domain}{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
            raw = resp.read()
            return json.loads(raw) if raw else {}
