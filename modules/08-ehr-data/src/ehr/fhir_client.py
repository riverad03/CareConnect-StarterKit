"""A small FHIR R4 REST client for the HealthLake and external FHIR backends.

Standard library plus botocore (which the Lambda runtime includes). Two transports:

- HealthLakeTransport signs every request with AWS Signature Version 4
  (service "healthlake") using the function's role credentials.
- HttpTransport talks to any FHIR R4 server, adding a bearer token from
  Secrets Manager when one is configured (public test servers need none).

Errors raise FhirError with the HTTP status and the interaction name only.
Response bodies are never included: an OperationOutcome can echo patient data.
Each request times out after `timeout` seconds so a slow server fails the
Genesys Cloud data action instead of hanging it.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterator, Optional

FHIR_JSON = "application/fhir+json"


class FhirError(RuntimeError):
    def __init__(self, status: Optional[int], interaction: str):
        super().__init__(f"FHIR {interaction} failed (HTTP {status})")
        self.status = status
        self.interaction = interaction


# A transport sends (method, url, headers, body) and returns (status, body bytes).
Transport = Callable[[str, str, dict, Optional[bytes], float], tuple[int, bytes]]


def _send(method: str, url: str, headers: dict, body: Optional[bytes], timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, method=method, data=body, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - configured https base URL
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (urllib.error.URLError, TimeoutError):
        return 0, b""


class HealthLakeTransport:
    """SigV4-signed requests to an AWS HealthLake data store."""

    def __init__(self, region: str, credentials: Any = None, send: Transport = _send):
        self.region = region
        self._credentials = credentials
        self._send = send

    def _creds(self):
        if self._credentials is None:
            import boto3

            return boto3.session.Session().get_credentials().get_frozen_credentials()
        return self._credentials

    def __call__(self, method: str, url: str, headers: dict, body: Optional[bytes], timeout: float) -> tuple[int, bytes]:
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest

        request = AWSRequest(method=method, url=url, data=body, headers=headers)
        SigV4Auth(self._creds(), "healthlake", self.region).add_auth(request)
        return self._send(method, url, dict(request.headers), body, timeout)


class HttpTransport:
    """Plain HTTPS to an external FHIR R4 server, with an optional bearer token from Secrets Manager."""

    TOKEN_TTL_SECONDS = 300

    def __init__(self, token_secret_arn: Optional[str] = None, read_secret: Optional[Callable[[str], str]] = None,
                 send: Transport = _send):
        self.token_secret_arn = token_secret_arn
        self._read_secret = read_secret or self._from_secrets_manager
        self._send = send
        self._token: Optional[str] = None
        self._loaded_at = 0.0

    @staticmethod
    def _from_secrets_manager(arn: str) -> str:
        import boto3

        return boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"]

    def __call__(self, method: str, url: str, headers: dict, body: Optional[bytes], timeout: float) -> tuple[int, bytes]:
        if self.token_secret_arn:
            if self._token is None or time.monotonic() - self._loaded_at > self.TOKEN_TTL_SECONDS:
                self._token = self._read_secret(self.token_secret_arn)
                self._loaded_at = time.monotonic()
            headers = {**headers, "Authorization": f"Bearer {self._token}"}
        return self._send(method, url, headers, body, timeout)


class FhirClient:
    def __init__(self, base_url: str, transport: Transport, timeout: float = 3.0):
        if not base_url.startswith("https://"):
            raise ValueError("FHIR base URL must use https")
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self.timeout = timeout

    def _request(self, method: str, url: str, interaction: str, body: Optional[dict] = None,
                 ok: tuple[int, ...] = (200, 201)) -> Optional[dict]:
        headers = {"Accept": FHIR_JSON}
        data = None
        if body is not None:
            headers["Content-Type"] = FHIR_JSON
            data = json.dumps(body, separators=(",", ":")).encode()
        for attempt in range(2):
            status, raw = self._transport(method, url, headers, data, self.timeout)
            if status in ok:
                return json.loads(raw) if raw else {}
            if status == 404 and interaction in ("read", "delete"):
                return None
            if status in (429, 500, 502, 503, 504) and attempt == 0:
                time.sleep(0.3)
                continue
            raise FhirError(status, interaction)
        raise FhirError(None, interaction)

    def _url(self, resource_type: str, resource_id: str) -> str:
        # safe="" so an ID can never add path segments (for example "a/../b").
        return f"{self.base_url}/{urllib.parse.quote(resource_type, safe='')}/{urllib.parse.quote(resource_id, safe='')}"

    def read(self, resource_type: str, resource_id: str) -> Optional[dict]:
        return self._request("GET", self._url(resource_type, resource_id), "read")

    def put(self, resource: dict) -> dict:
        """Create or update with the resource's own ID (idempotent)."""
        return self._request("PUT", self._url(resource["resourceType"], resource["id"]), "update", resource) or {}

    def delete(self, resource_type: str, resource_id: str) -> None:
        self._request("DELETE", self._url(resource_type, resource_id), "delete",
                      ok=(200, 202, 204))

    def search(self, resource_type: str, params: dict[str, str], max_pages: int = 5) -> Iterator[dict]:
        """Yield matching resources, following `next` links up to max_pages."""
        url: Optional[str] = f"{self.base_url}/{resource_type}?{urllib.parse.urlencode(params)}"
        for _ in range(max_pages):
            if not url:
                return
            bundle = self._request("GET", url, "search") or {}
            for entry in bundle.get("entry", []):
                resource = entry.get("resource")
                if resource and resource.get("resourceType") == resource_type:
                    yield resource
            url = next((link["url"] for link in bundle.get("link", []) if link.get("relation") == "next"), None)
