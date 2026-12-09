"""A minimal Genesys Cloud Web Messaging guest, for the try_it driver and sandbox tests.

Opens a guest session on a web messaging deployment, sends text, and collects
the bot's replies, using the Web Messaging guest WebSocket API
(wss://webmessaging.<domain>/v1). It acts like a patient typing in the
Messenger, so it exercises the real deployment, flows and data actions.

Only synthetic data should ever be sent through this client.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

import websockets


@dataclass
class Reply:
    text: str
    received_at: float
    quick_replies: list[str] = field(default_factory=list)
    raw_type: str = ""


class Guest:
    def __init__(self, domain: str, deployment_id: str):
        self.url = f"wss://webmessaging.{domain}/v1?deploymentId={deployment_id}"
        self.deployment_id = deployment_id
        self.token = str(uuid.uuid4())
        self.ws = None
        self.replies: list[Reply] = []
        self.frames: list[dict] = []  # everything received, for debugging
        self._reader: Optional[asyncio.Task] = None

    async def __aenter__(self) -> "Guest":
        self.ws = await websockets.connect(self.url, open_timeout=15, ping_interval=20)
        await self._send({"action": "configureSession", "deploymentId": self.deployment_id, "token": self.token})
        self._reader = asyncio.create_task(self._read())
        await self.wait_for(lambda f: f.get("class") == "SessionResponse", timeout=15, frames=True)
        return self

    async def __aexit__(self, *exc) -> None:
        if self._reader:
            self._reader.cancel()
        if self.ws:
            await self.ws.close()

    async def _send(self, payload: dict) -> None:
        await self.ws.send(json.dumps(payload))

    async def _read(self) -> None:
        async for raw in self.ws:
            frame = json.loads(raw)
            self.frames.append(frame)
            body = frame.get("body") or {}
            if frame.get("class") == "StructuredMessage" and body.get("direction") == "Outbound":
                quick = [
                    (c.get("quickReply") or {}).get("text") or (c.get("quickReply") or {}).get("payload", "")
                    for c in body.get("content") or [] if c.get("contentType") == "QuickReply"
                ]
                text = body.get("text") or ""
                if text or quick:
                    self.replies.append(Reply(text=text, received_at=time.monotonic(), quick_replies=quick, raw_type=body.get("type", "")))

    async def say(self, text: str) -> float:
        """Send a guest message. Returns the send time (monotonic)."""
        sent = time.monotonic()
        await self._send({"action": "onMessage", "token": self.token, "message": {"type": "Text", "text": text}})
        return sent

    async def wait_for(self, predicate, timeout: float = 30, frames: bool = False, after: int = 0):
        """Wait until a reply (or frame) matches. Returns it, or raises TimeoutError."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            items = self.frames if frames else self.replies[after:]
            for item in items:
                if predicate(item):
                    return item
            await asyncio.sleep(0.2)
        raise TimeoutError("timed out waiting for the expected message")

    async def wait_for_text(self, fragment: str, timeout: float = 30, after: int = 0) -> Reply:
        return await self.wait_for(lambda r: fragment.lower() in r.text.lower(), timeout=timeout, after=after)
