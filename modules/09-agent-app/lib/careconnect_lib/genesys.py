# GENERATED from shared/python/careconnect_lib/genesys.py by scripts/sync_helpers.py.
# Do not edit this copy. Edit the source in shared/ and re-run the sync.
"""A small Genesys Cloud Platform API client for AWS-side code.

This is where AWS calls back into Genesys Cloud. It uses an OAuth
client-credentials grant, with the client ID and secret read at runtime from
AWS Secrets Manager (module 12's format: {"client_id": ..., "client_secret": ...}).
Credentials are never passed in environment variables or logged.

- The access token is cached in the module, so warm Lambda invocations reuse it
  until 60 seconds before it expires.
- 429 and 5xx responses are retried up to 3 times, honoring Retry-After.
- Errors raise GenesysError with the HTTP status and a short operation name.
  Response bodies are never included: they can contain conversation data.

Standard library only (plus boto3 from the Lambda runtime for Secrets Manager).

Example:
    from careconnect_lib.genesys import GenesysClient

    client = GenesysClient(region="us-west-2", secret_arn=SECRET_ARN)
    attributes = client.get_participant_attributes(conversation_id, ["careconnect.intent"])
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterable, Optional

# Genesys Cloud region -> login/API domain (https://developer.genesys.cloud/platform/api/).
DOMAINS = {
    "us-east-1": "mypurecloud.com", "us-east-2": "use2.us-gov-pure.cloud", "us-west-2": "usw2.pure.cloud",
    "ca-central-1": "cac1.pure.cloud", "sa-east-1": "sae1.pure.cloud", "eu-west-1": "mypurecloud.ie",
    "eu-west-2": "euw2.pure.cloud", "eu-central-1": "mypurecloud.de", "eu-central-2": "euc2.pure.cloud",
    "ap-south-1": "aps1.pure.cloud", "ap-northeast-1": "mypurecloud.jp", "ap-northeast-2": "apne2.pure.cloud",
    "ap-northeast-3": "apne3.pure.cloud", "ap-southeast-2": "mypurecloud.com.au", "me-central-1": "mec1.pure.cloud",
}

TIMEOUT_SECONDS = 5
MAX_RETRIES = 3
_RETRYABLE = {429, 500, 502, 503, 504}

# token cache shared by every client in this process: {secret_arn: (token, expires_at_monotonic)}
_tokens: dict[str, tuple[str, float]] = {}


class GenesysError(RuntimeError):
    """A Platform API call failed. Safe to log: holds only the status and operation."""

    def __init__(self, status: Optional[int], operation: str):
        super().__init__(f"Genesys Cloud {operation} failed (HTTP {status})")
        self.status = status
        self.operation = operation


def _read_credentials(secret_arn: str) -> tuple[str, str]:
    import boto3  # Lambda runtime provides boto3; imported lazily so tests can avoid it

    value = json.loads(boto3.client("secretsmanager").get_secret_value(SecretId=secret_arn)["SecretString"])
    return value["client_id"], value["client_secret"]


# A transport takes a urllib Request and returns (status, headers, body bytes).
Transport = Callable[[urllib.request.Request], tuple[int, dict, bytes]]


def _urllib_transport(request: urllib.request.Request) -> tuple[int, dict, bytes]:
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - fixed https host
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), b""
    except (urllib.error.URLError, TimeoutError):
        return 0, {}, b""


class GenesysClient:
    def __init__(self, region: str, secret_arn: str, transport: Optional[Transport] = None,
                 credentials: Optional[Callable[[str], tuple[str, str]]] = None,
                 sleep: Callable[[float], None] = time.sleep):
        if region not in DOMAINS:
            raise ValueError(f"unknown Genesys Cloud region '{region}'")
        self.domain = DOMAINS[region]
        self.secret_arn = secret_arn
        self._transport = transport or _urllib_transport
        self._credentials = credentials or _read_credentials
        self._sleep = sleep

    # ------------------------------------------------------------------ auth

    def _token(self) -> str:
        cached = _tokens.get(self.secret_arn)
        if cached and cached[1] > time.monotonic():
            return cached[0]
        client_id, client_secret = self._credentials(self.secret_arn)
        basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        request = urllib.request.Request(
            f"https://login.{self.domain}/oauth/token", method="POST",
            data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(),
            headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
        )
        status, _, body = self._transport(request)
        if status != 200:
            raise GenesysError(status, "login")
        payload = json.loads(body)
        _tokens[self.secret_arn] = (payload["access_token"], time.monotonic() + int(payload.get("expires_in", 3600)) - 60)
        return payload["access_token"]

    # ------------------------------------------------------------------ requests

    def request(self, method: str, path: str, body: Any = None, operation: str = "request") -> Any:
        data = None if body is None else json.dumps(body).encode()
        for attempt in range(MAX_RETRIES + 1):
            request = urllib.request.Request(
                f"https://api.{self.domain}{path}", method=method, data=data,
                headers={"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json"},
            )
            status, headers, raw = self._transport(request)
            if 200 <= status < 300:
                return json.loads(raw) if raw else None
            if status == 401 and attempt == 0:
                _tokens.pop(self.secret_arn, None)  # token revoked or expired early: log in again once
                continue
            if (status in _RETRYABLE or status == 0) and attempt < MAX_RETRIES:
                retry_after = headers.get("Retry-After") or headers.get("retry-after")
                self._sleep(min(float(retry_after), 10.0) if retry_after else 0.5 * (2 ** attempt))
                continue
            raise GenesysError(status, operation)
        raise GenesysError(None, operation)

    def get(self, path: str, operation: str = "get") -> Any:
        return self.request("GET", path, operation=operation)

    def post(self, path: str, body: Any, operation: str = "post") -> Any:
        return self.request("POST", path, body, operation=operation)

    # ------------------------------------------------------------------ helpers

    def get_participant_attributes(self, conversation_id: str, keys: Iterable[str]) -> dict[str, str]:
        """Return only the requested participant data keys from the customer participant.

        Every other attribute is discarded here, before the caller sees it, so
        code downstream can't store or log participant data it didn't ask for.
        """
        wanted = set(keys)
        conversation = self.get(f"/api/v2/conversations/{urllib.parse.quote(conversation_id)}",
                                operation="get_conversation") or {}
        found: dict[str, str] = {}
        for participant in conversation.get("participants", []):
            if participant.get("purpose") not in ("customer", "external"):
                continue
            for key, value in (participant.get("attributes") or {}).items():
                if key in wanted and key not in found:
                    found[key] = value
        return found


def clear_token_cache() -> None:
    _tokens.clear()
