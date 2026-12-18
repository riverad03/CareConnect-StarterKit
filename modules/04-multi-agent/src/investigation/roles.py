"""Who is asking, and may they review? Answered by Genesys Cloud, on every call, failing closed.
The reviewer role lives in Genesys Cloud (requirement decision A1), so the review API doesn't keep its own list
of who may attest a fact. It asks Genesys Cloud:
- resolve(token): the caller's own access token goes to GET /api/v2/users/me?expand=authorization, which says who
  they are and which roles they hold. A short cache (30 seconds by default, keyed by a hash of the token, never
  the token) keeps a burst of calls from becoming a burst of requests, and a revoked role stops counting
  within that window.
- roles_of(user_id): the roles a user holds now, by user ID, with the service credential. The recheck uses it,
  because the reviewer's token is long gone by then.
Anything that isn't a clean, well-formed answer (a bad token, a network error, a server error, a reply that isn't
what the API documents) is "not authenticated", never "allowed". The token is never logged or put in an error.
The real calls are untested against Genesys Cloud: the tests use a scripted transport. Treat this as unverified
until it has been run against a sandbox org.
"""
from __future__ import annotations
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol
from careconnect_lib.genesys import DOMAINS
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_TOKEN = re.compile(r"^[A-Za-z0-9._~+/=-]{8,4096}$")
TIMEOUT_SECONDS = 5
Transport = Callable[[urllib.request.Request], tuple[int, dict, bytes]]
class AuthError(Exception):
    """The caller couldn't be identified. Says nothing about why."""
@dataclass(frozen=True)
class Identity:
    user_id: str                      # a Genesys Cloud user ID (a staff ID, not a patient's)
    roles: frozenset[str]             # role names
class RoleLookup(Protocol):
    def resolve(self, token: str) -> Identity: ...
    def roles_of(self, user_id: str) -> Optional[frozenset[str]]: ...
def urllib_transport(request: urllib.request.Request) -> tuple[int, dict, bytes]:
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - fixed https host
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), b""
    except (urllib.error.URLError, TimeoutError):
        return 0, {}, b""
def _identity(body: bytes) -> Identity:
    try:
        data = json.loads(body)
        user_id = data["id"]
        roles = data["authorization"]["roles"]
        names = frozenset(r["name"] for r in roles)
    except (ValueError, KeyError, TypeError):
        raise AuthError() from None
    if not isinstance(user_id, str) or not _UUID.match(user_id) or not all(isinstance(n, str) for n in names):
        raise AuthError()
    return Identity(user_id, names)
class GenesysRoleLookup:
    def __init__(self, region: str, *, client: Any = None, transport: Transport = urllib_transport, ttl_seconds: int = 30,
                 clock: Callable[[], float] = time.monotonic):
        if region not in DOMAINS:
            raise ValueError("unknown Genesys Cloud region")
        self.domain, self.client, self.transport, self.ttl, self.clock = DOMAINS[region], client, transport, ttl_seconds, clock
        self._cache: dict[str, tuple[float, Identity]] = {}
    def resolve(self, token: str) -> Identity:
        if not isinstance(token, str) or not _TOKEN.match(token):
            raise AuthError()
        key = hashlib.sha256(token.encode()).hexdigest()
        now = self.clock()
        cached = self._cache.get(key)
        if cached and now - cached[0] < self.ttl:
            return cached[1]
        request = urllib.request.Request(f"https://api.{self.domain}/api/v2/users/me?expand=authorization", method="GET",
                                         headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        status, _, body = self.transport(request)
        if status != 200:
            self._cache.pop(key, None)
            raise AuthError()
        identity = _identity(body)
        self._cache = {k: v for k, v in self._cache.items() if now - v[0] < self.ttl}       # drop expired entries; bounded by the window
        self._cache[key] = (now, identity)
        return identity
    def roles_of(self, user_id: str) -> Optional[frozenset[str]]:
        """The roles a user holds now, or None when that can't be established (which counts as holding none)."""
        if self.client is None or not isinstance(user_id, str) or not _UUID.match(user_id):
            return None
        try:
            data = self.client.get(f"/api/v2/users/{user_id}?expand=authorization", operation="get_user_roles")
            return frozenset(r["name"] for r in data["authorization"]["roles"])
        except Exception:     # noqa: BLE001 - any failure means "can't tell", which is "no"
            return None
