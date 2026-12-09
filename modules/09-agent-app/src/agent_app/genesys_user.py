"""Platform API calls made with the signed-in agent's own token (never a service credential).

This is where Genesys Cloud and AWS meet: Genesys Cloud vouches for the person
on the other end of the WebSocket: who they are, and that they're an agent on
the conversation they asked for. The token is used for these two calls and
then dropped.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Optional

TIMEOUT_SECONDS = 4


class NotAllowed(Exception):
    def __init__(self, code: str):   # "unauthorized" | "forbidden"
        super().__init__(code)
        self.code = code


def _urllib_get(url: str, token: str) -> tuple[int, Optional[dict]]:
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as r:  # noqa: S310 - fixed https Genesys domain
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, None


def agent_on_conversation(api_domain: str, token: str, conversation_id: str,
                          get: Callable[[str, str], tuple[int, Optional[dict]]] = _urllib_get) -> str:
    """The user ID if the token's user is an agent participant on the conversation. Raises NotAllowed otherwise."""
    base = f"https://api.{api_domain}"
    status, me = get(f"{base}/api/v2/users/me", token)
    if status != 200 or not me or not me.get("id"):
        raise NotAllowed("unauthorized")
    status, conversation = get(f"{base}/api/v2/conversations/{urllib.parse.quote(conversation_id)}", token)
    if status in (401,):
        raise NotAllowed("unauthorized")
    if status != 200 or not conversation:
        raise NotAllowed("forbidden")
    agents = {p.get("userId") for p in conversation.get("participants", []) if p.get("purpose") == "agent"}
    if me["id"] not in agents:
        raise NotAllowed("forbidden")
    return me["id"]
