"""Where a task waiting for a person keeps the state machine's wait token.
Step Functions pauses at the wait state until something calls SendTaskSuccess with the token it handed out. This holds
the token between those two moments. It is a credential for that one pause, so it is stored only in the encrypted table,
never logged, and handed out at most once: `take` reads and deletes in one step, so two callers can't both release the
same wait. The token is not an identifier and never leaves this module's functions.
"""
from __future__ import annotations
import re
from typing import Any, Optional, Protocol
_TASK = re.compile(r"^tsk_[A-Za-z0-9_-]{32}$")
class WaitStore(Protocol):
    def put(self, task_id: str, token: str, expires_at: int) -> None: ...
    def take(self, task_id: str) -> Optional[str]: ...
def _check(task_id: str, token: str = "x") -> None:
    if not _TASK.match(task_id or ""):
        raise ValueError("not a task ID")
    if not isinstance(token, str) or not token:
        raise ValueError("no token")
class MemoryWaitStore:
    def __init__(self) -> None:
        self._tokens: dict[str, str] = {}
    def put(self, task_id: str, token: str, expires_at: int) -> None:
        _check(task_id, token)
        self._tokens[task_id] = token
    def take(self, task_id: str) -> Optional[str]:
        _check(task_id)
        return self._tokens.pop(task_id, None)
class DynamoWaitStore:
    def __init__(self, table_name: str, client: Any = None):
        self.table = table_name
        if client is None:
            import boto3
            client = boto3.client("dynamodb")
        self.client = client
    def put(self, task_id: str, token: str, expires_at: int) -> None:
        _check(task_id, token)
        self.client.put_item(TableName=self.table, Item={"pk": {"S": f"TASK#{task_id}"}, "sk": {"S": "WAIT"}, "token": {"S": token},
                                                         "expires_at": {"N": str(int(expires_at))}})
    def take(self, task_id: str) -> Optional[str]:
        _check(task_id)
        response = self.client.delete_item(TableName=self.table, Key={"pk": {"S": f"TASK#{task_id}"}, "sk": {"S": "WAIT"}}, ReturnValues="ALL_OLD")
        old = response.get("Attributes")
        return old["token"]["S"] if old else None
