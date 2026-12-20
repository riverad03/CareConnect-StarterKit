"""A DynamoDB client wrapper for tests on moto.

Real DynamoDB evaluates each conditional write atomically, so of several racing writes with the same expected version
exactly one succeeds. moto runs in this process and doesn't lock: on a multi-core runner two threads can both pass the
same condition (GitHub Actions, December 2026). Racing tests wrap the moto client in this, so each call runs alone,
as on DynamoDB. The threads still race and still use the same stale version, so the condition is still what's tested.
"""
from __future__ import annotations
import threading
from typing import Any
class SerialClient:
    def __init__(self, client: Any):
        self._client = client
        self._lock = threading.Lock()
    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._client, name)
        if not callable(attr):
            return attr
        def call(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                return attr(*args, **kwargs)
        return call
