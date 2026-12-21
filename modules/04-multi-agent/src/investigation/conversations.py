"""Which chat a review belongs to, who may see it from that chat, and whether the chat is still going.
Genesys Cloud and AWS meet here in three small ways, all by opaque Genesys Cloud IDs (a conversation ID is already allowed in logs):
- links: when the AVA asks about a procedure, the bridge links that conversation to the task. The review panel (web/) asks for "the
  review for this conversation", and the chat-end handler asks "which task was this chat about?". Two table items per link:
      CONV#<conversation_id>  LINK          the task, and whether the chat has ended
      TASK#<task_id>          CONVERSATION  the conversation (the latest one, when a task is asked about in two chats)
- participation: the panel's caller must be an agent on the conversation. Genesys Cloud decides, with the caller's OWN token
  (GET /api/v2/conversations/{id}); a refusal, an error or any other answer is "no" (fail closed).
- liveness: is the patient's side of the chat still open? Asked with the service credential. Only a live chat defers the review's
  workitem to the chat-end event; a conversation that isn't found (an eval task, the harness) or has ended opens it at once.
- the workitem (the panel also opens on a workitem in the review queue, when the patient is no longer in a chat): the caller must be
  the workitem's assignee. Genesys Cloud decides which workitems the caller can see (GET /api/v2/taskmanagement/workitems/{id} with
  the caller's OWN token); the review's task ID is the workitem's externalTag. Anything unclear is "no" (fail closed).
No patient data is read or kept: IDs, and a true or false.
"""
from __future__ import annotations
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol
from careconnect_lib import logs
from careconnect_lib.genesys import DOMAINS
from . import observability  # noqa: F401  (registers the investigation log fields)
_CONVERSATION = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_TASK = re.compile(r"^tsk_[A-Za-z0-9_-]{32}$")
TIMEOUT_SECONDS = 5
Transport = Callable[[urllib.request.Request], "tuple[int, dict, bytes]"]
def is_conversation_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_CONVERSATION.match(value))
@dataclass(frozen=True)
class Link:
    task_id: str
    ended: bool = False          # the patient's side of the chat has ended
class ConversationLinks(Protocol):
    def link(self, conversation_id: str, task_id: str, expires_at: int) -> None: ...
    def get(self, conversation_id: str) -> Optional[Link]: ...
    def conversation_of(self, task_id: str) -> Optional[str]: ...
    def mark_ended(self, conversation_id: str) -> Optional[Link]: ...
def _check(conversation_id: str, task_id: str = "tsk_" + "A" * 32) -> None:
    if not is_conversation_id(conversation_id) or not _TASK.match(task_id or ""):
        raise ValueError("not a conversation ID and a task ID")
class MemoryLinks:
    def __init__(self) -> None:
        self._links: dict[str, Link] = {}
        self._by_task: dict[str, str] = {}
    def link(self, conversation_id: str, task_id: str, expires_at: int) -> None:
        _check(conversation_id, task_id)
        held = self._links.get(conversation_id)
        self._links[conversation_id] = Link(task_id, held.ended if held and held.task_id == task_id else False)
        self._by_task[task_id] = conversation_id
    def get(self, conversation_id: str) -> Optional[Link]:
        return self._links.get(conversation_id) if is_conversation_id(conversation_id) else None
    def conversation_of(self, task_id: str) -> Optional[str]:
        return self._by_task.get(task_id)
    def mark_ended(self, conversation_id: str) -> Optional[Link]:
        held = self.get(conversation_id)
        if held is None:
            return None
        self._links[conversation_id] = Link(held.task_id, True)
        return self._links[conversation_id]
class DynamoLinks:
    def __init__(self, table_name: str, client: Any = None):
        self.table = table_name
        if client is None:
            import boto3
            client = boto3.client("dynamodb")
        self.client = client
    def link(self, conversation_id: str, task_id: str, expires_at: int) -> None:
        _check(conversation_id, task_id)
        ttl = {"N": str(int(expires_at))}
        self._put_link(conversation_id, task_id, ttl)
        self.client.put_item(TableName=self.table, Item={"pk": {"S": f"TASK#{task_id}"}, "sk": {"S": "CONVERSATION"},
                                                        "conversation_id": {"S": conversation_id}, "expires_at": ttl})
    def _put_link(self, conversation_id: str, task_id: str, ttl: dict) -> None:
        # A chat that already ended stays ended when the same task is linked again; a different task starts fresh.
        held = self.get(conversation_id)
        ended = bool(held and held.task_id == task_id and held.ended)
        self.client.put_item(TableName=self.table, Item={"pk": {"S": f"CONV#{conversation_id}"}, "sk": {"S": "LINK"},
                                                        "task_id": {"S": task_id}, "ended": {"BOOL": ended}, "expires_at": ttl})
    def get(self, conversation_id: str) -> Optional[Link]:
        if not is_conversation_id(conversation_id):
            return None
        item = self.client.get_item(TableName=self.table, Key={"pk": {"S": f"CONV#{conversation_id}"}, "sk": {"S": "LINK"}},
                                    ConsistentRead=True).get("Item")
        return Link(item["task_id"]["S"], bool(item.get("ended", {}).get("BOOL"))) if item else None
    def conversation_of(self, task_id: str) -> Optional[str]:
        if not _TASK.match(task_id or ""):
            return None
        item = self.client.get_item(TableName=self.table, Key={"pk": {"S": f"TASK#{task_id}"}, "sk": {"S": "CONVERSATION"}},
                                    ConsistentRead=True).get("Item")
        return item["conversation_id"]["S"] if item else None
    def mark_ended(self, conversation_id: str) -> Optional[Link]:
        if not is_conversation_id(conversation_id):
            return None
        try:
            response = self.client.update_item(
                TableName=self.table, Key={"pk": {"S": f"CONV#{conversation_id}"}, "sk": {"S": "LINK"}}, UpdateExpression="SET ended = :t",
                ConditionExpression="attribute_exists(pk)", ExpressionAttributeValues={":t": {"BOOL": True}}, ReturnValues="ALL_NEW")
        except self.client.exceptions.ConditionalCheckFailedException:
            return None
        return Link(response["Attributes"]["task_id"]["S"], True)
# ----------------------------------------------------------------------------- liveness (service credential)
class GenesysConversations:
    """Is the patient's side of this chat still open? Anything but a clear "yes" is False, which opens the workitem at once."""
    def __init__(self, client: Any):
        self.client = client
    def is_live(self, conversation_id: str) -> bool:
        if not is_conversation_id(conversation_id):
            return False
        try:
            conversation = self.client.get(f"/api/v2/conversations/{conversation_id}", operation="get_conversation") or {}
        except Exception as exc:     # noqa: BLE001 - 404 (not a conversation), or any failure: nothing may wait on a chat we can't see
            logs.info("conversation_live", outcome="unknown", conversation_id=conversation_id, error_type=type(exc).__name__)
            return False
        customers = [p for p in conversation.get("participants") or [] if p.get("purpose") in ("customer", "external")]
        live = bool(customers) and any(not p.get("endTime") for p in customers)
        logs.info("conversation_live", outcome="live" if live else "ended", conversation_id=conversation_id)
        return live
# ----------------------------------------------------------------------------- participation (the caller's own token)
class Participation(Protocol):
    def is_agent_on(self, token: str, conversation_id: str, user_id: str) -> bool: ...
def _urllib_transport(request: urllib.request.Request) -> tuple[int, dict, bytes]:
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - fixed https host
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), b""
    except (urllib.error.URLError, TimeoutError):
        return 0, {}, b""
class GenesysParticipation:
    """Genesys Cloud vouches for the caller: GET /api/v2/conversations/{id} with the caller's own token, which only shows the
    conversation to someone allowed to see it. The caller must also be an agent participant on it. Not 200, a bad body, or no
    match is False. The token is used for this one call and never logged."""
    def __init__(self, region: str, transport: Transport = _urllib_transport):
        if region not in DOMAINS:
            raise ValueError("unknown Genesys Cloud region")
        self.domain, self.transport = DOMAINS[region], transport
    def is_agent_on(self, token: str, conversation_id: str, user_id: str) -> bool:
        if not is_conversation_id(conversation_id) or not isinstance(token, str) or not token:
            return False
        request = urllib.request.Request(f"https://api.{self.domain}/api/v2/conversations/{conversation_id}", method="GET",
                                         headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        status, _, body = self.transport(request)
        if status != 200:
            return False
        try:
            participants = json.loads(body)["participants"]
            return any(p.get("purpose") in ("agent", "user") and p.get("userId") == user_id for p in participants)
        except (ValueError, KeyError, TypeError, AttributeError):
            return False
# ----------------------------------------------------------------------------- the workitem (the caller's own token)
@dataclass(frozen=True)
class WorkitemFacts:
    task_id: str                 # the workitem's externalTag: the review's task ID
    assignee_id: Optional[str]   # the Genesys Cloud user the workitem is assigned to (None: nobody)
    closed: bool                 # statusCategory Closed (the review was decided or ended: the assignment is gone)
class Workitems(Protocol):
    def facts(self, token: str, workitem_id: str) -> Optional[WorkitemFacts]: ...
class GenesysWorkitems:
    """Genesys Cloud vouches for the caller: GET /api/v2/taskmanagement/workitems/{id} with the caller's own token (needs workitems:workitem:view,
    and the token needs the workitems:readonly scope). Only a workitem of this module's worktype counts, so another worktype's workitem can't be
    used to name a review. Not 200, a bad body, another worktype or an externalTag that isn't a task ID is None. The token is used for this
    one call and never logged."""
    def __init__(self, region: str, worktype_id: str, transport: Transport = _urllib_transport):
        if region not in DOMAINS:
            raise ValueError("unknown Genesys Cloud region")
        self.domain, self.worktype_id, self.transport = DOMAINS[region], worktype_id, transport
    def facts(self, token: str, workitem_id: str) -> Optional[WorkitemFacts]:
        if not self.worktype_id or not is_conversation_id(workitem_id) or not isinstance(token, str) or not token:
            return None
        request = urllib.request.Request(f"https://api.{self.domain}/api/v2/taskmanagement/workitems/{workitem_id}", method="GET",
                                         headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        status, _, body = self.transport(request)
        if status != 200:
            return None
        try:
            item = json.loads(body)
            task_id = item.get("externalTag")
            if (item.get("typeId") or (item.get("type") or {}).get("id")) != self.worktype_id or not _TASK.match(task_id or ""):
                return None
            assignee = (item.get("assignee") or {}).get("id")
            return WorkitemFacts(task_id, assignee if isinstance(assignee, str) and assignee else None, item.get("statusCategory") == "Closed")
        except (ValueError, TypeError, AttributeError):
            return None
