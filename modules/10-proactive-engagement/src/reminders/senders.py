"""Channel senders. Each delivers one reminder through Genesys Cloud and returns a Genesys ID (safe to log).

This is where AWS and Genesys Cloud meet: AWS hands the message to Genesys
Cloud. AWS decides *when*, Genesys Cloud owns the channel. Adding a channel
(for example WhatsApp) means one more class with the same `send` method, plus
its Genesys objects in infra/.

Message text is built by the caller at send time and passed straight through;
nothing here stores or logs it.
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Optional, Protocol

E164_HINT = "E.164, for example +15555550100"


class Sender(Protocol):
    channel: str
    needs_address: bool

    def send(self, reminder_id: str, address: Optional[str], text: str) -> str: ...


class OpenMessagingSender:
    """Agentless open message. Genesys Cloud POSTs it to the module's inbox webhook (the demo stand-in for an app)."""

    channel = "open_messaging"
    needs_address = False

    def __init__(self, genesys: Any, integration_id: str, inbox_address: str):
        self.genesys = genesys
        self.integration_id = integration_id
        self.inbox_address = inbox_address

    def send(self, reminder_id: str, address: Optional[str], text: str) -> str:
        body = {"fromAddress": self.integration_id, "toAddress": address or self.inbox_address,
                "toAddressMessengerType": "open", "textBody": text}
        result = self.genesys.post("/api/v2/conversations/messages/agentless", body, operation="send_open_message") or {}
        return result.get("conversationId", "")


class SmsSender:
    """Agentless SMS from an org SMS number (optional; the sandbox org has none)."""

    channel = "sms"
    needs_address = True

    def __init__(self, genesys: Any, from_number: str):
        self.genesys = genesys
        self.from_number = from_number

    def send(self, reminder_id: str, address: Optional[str], text: str) -> str:
        body = {"fromAddress": self.from_number, "toAddress": address, "toAddressMessengerType": "sms", "textBody": text}
        result = self.genesys.post("/api/v2/conversations/messages/agentless", body, operation="send_sms") or {}
        return result.get("conversationId", "")


class VoiceSender:
    """Adds one contact to an always-running agentless campaign; the outbound flow reads `message` aloud.

    The contact ID is the reminder ID, so a retry can't add a second contact.
    The message (with the first name) stays in the Genesys contact list until
    `cleanup` deletes the contact after the call.
    """

    channel = "voice"
    needs_address = True

    def __init__(self, genesys: Any, contact_list_id: str):
        self.genesys = genesys
        self.contact_list_id = contact_list_id

    def _contact_path(self, reminder_id: str = "") -> str:
        base = f"/api/v2/outbound/contactlists/{urllib.parse.quote(self.contact_list_id)}/contacts"
        return f"{base}/{urllib.parse.quote(reminder_id)}" if reminder_id else base

    def send(self, reminder_id: str, address: Optional[str], text: str) -> str:
        contact = {"id": reminder_id, "contactListId": self.contact_list_id, "callable": True,
                   "data": {"reminder_id": reminder_id, "phone": address, "message": text}}
        self.genesys.post(self._contact_path() + "?priority=true", [contact], operation="add_contact")
        return reminder_id

    def cleanup(self, reminder_id: str) -> str:
        """Delete the contact once the dialer has a final result. Returns 'deleted', 'pending' or 'gone'."""
        from careconnect_lib.genesys import GenesysError

        try:
            contact = self.genesys.get(self._contact_path(reminder_id), operation="get_contact") or {}
        except GenesysError as exc:
            if exc.status == 404:
                return "gone"
            raise
        records = contact.get("callRecords") or {}
        if not any(r.get("lastResult") for r in records.values()):
            return "pending"
        self.genesys.request("DELETE", self._contact_path(reminder_id), operation="delete_contact")
        return "deleted"


def make_sender(channel: str, genesys: Any, cfg: dict) -> Sender:
    if channel == "open_messaging":
        return OpenMessagingSender(genesys, cfg["open_messaging_integration_id"], cfg["inbox_address"])
    if channel == "sms":
        return SmsSender(genesys, cfg["sms_from_number"])
    if channel == "voice":
        return VoiceSender(genesys, cfg["voice_contact_list_id"])
    raise ValueError(f"unknown channel '{channel}'")
