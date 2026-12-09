"""Open a CareConnect benefits case in ServiceNow through the Table API.

Module 08's write function invokes this function (lambda:InvokeFunction) when
a patient confirms a benefits case and connectors.servicenow.enabled is true.

    1. Validate the request against schemas/open_case.input.schema.json and
       refuse anything that looks like a patient identifier.
    2. Read the instance URL, user and password from Secrets Manager.
    3. Look for a record with this correlation ID (a hash of module 08's confirmation
       ID). If an earlier attempt already opened one, return it.
    4. Otherwise POST a new record and return its number.

**This is where AWS meets ServiceNow.** Basic auth over HTTPS to
https://<instance>.service-now.com/api/now/table/<table>. The record holds the
case label, the procedure and plan labels, the determination and the
conversation ID, and "CareConnect demo, synthetic data". A person looks the
patient up in the EHR stand-in; ServiceNow never gets a patient identifier.
"""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, validate

logs.register_safe_fields("case_number", "correlation_id", "table", "http_status")
logs.set_context(module="servicenow")

HTTP_TIMEOUT_SECONDS = 4  # two calls at most, inside module 08's write timeout
INSTANCE_URL = re.compile(r"^https://[a-z0-9][a-z0-9-]{0,62}\.service-now\.com$")
TABLE = re.compile(r"^[a-z][a-z0-9_]{0,79}$")

# Anything that looks like an identifier is refused, even inside a label.
IDENTIFIER_LIKE = [
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),           # a date
    re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b"),     # a date
    re.compile(r"(?:\d[\s().-]?){7,}"),              # a phone or record number
    re.compile(r"\bpr_[A-Za-z0-9_-]{8,}"),           # a patient reference
    re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", re.I),  # an email address
]
TEXT_FIELDS = ("case_label", "procedure", "plan")


class ServiceNowError(RuntimeError):
    """ServiceNow refused or failed the request. The message holds the HTTP status only."""


def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the package")


@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_schemas_dir() / f"{name}.schema.json").read_text(encoding="utf-8"))


def check_request(request: Any) -> dict:
    validate(schema("open_case.input"), request)
    for name in TEXT_FIELDS:
        if any(p.search(request[name]) for p in IDENTIFIER_LIKE):
            raise InvalidInput(f"{name}: looks like it contains an identifier")
    return request


def record_fields(request: dict) -> dict:
    """The ServiceNow record. Every value comes from the request; nothing about the patient."""
    lines = [
        f"{request['case_label']}: a person follows up about approval for {request['procedure']}.",
        f"Plan: {request['plan']}. Check result: {request['determination']}.",
    ]
    if request.get("conversation_id"):
        lines.append(f"Genesys Cloud conversation: {request['conversation_id']}.")
    lines.append("CareConnect demo, synthetic data. Look the patient up in the CareConnect EHR stand-in.")
    return {
        "short_description": f"{request['case_label']}: {request['procedure']}"[:160],
        "description": "\n".join(lines),
        "correlation_id": request["correlation_id"],
        "correlation_display": "CareConnect",
    }


# ----------------------------------------------------------------- the Table API

@lru_cache(maxsize=1)
def credentials() -> dict:
    """{instance_url, username, password} from Secrets Manager (cached for the function's lifetime)."""
    import boto3

    secret = json.loads(boto3.client("secretsmanager").get_secret_value(
        SecretId=config.get("SERVICENOW_SECRET_ARN"))["SecretString"])
    missing = [k for k in ("instance_url", "username", "password") if not secret.get(k)]
    if missing:
        raise RuntimeError("ServiceNow secret is missing: " + ", ".join(missing))
    secret["instance_url"] = secret["instance_url"].rstrip("/")
    if not INSTANCE_URL.match(secret["instance_url"]):
        raise RuntimeError("ServiceNow secret: instance_url must be https://<instance>.service-now.com")
    return secret


def send(method: str, url: str, creds: dict, body: dict | None = None) -> dict:
    token = base64.b64encode(f"{creds['username']}:{creds['password']}".encode()).decode()
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Basic {token}", "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:  # nosec B310 - https only (checked)
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raise ServiceNowError(f"ServiceNow returned HTTP {exc.code}") from None


def open_case(request: dict, table: str, creds: dict, http: Callable[..., dict] = send) -> dict:
    base = f"{creds['instance_url']}/api/now/table/{table}"
    query = urllib.parse.urlencode({"sysparm_query": f"correlation_id={request['correlation_id']}",
                                    "sysparm_fields": "number", "sysparm_limit": "1"})
    found = (http("GET", f"{base}?{query}", creds).get("result") or [])
    if found and found[0].get("number"):
        return {"status": "existing", "case_number": found[0]["number"]}
    created = http("POST", f"{base}?sysparm_fields=number", creds, record_fields(request)).get("result") or {}
    if not created.get("number"):
        raise ServiceNowError("ServiceNow returned no record number")
    return {"status": "created", "case_number": created["number"]}


def handle(event: Any, creds_factory: Callable[[], dict] = credentials, http: Callable[..., dict] = send) -> dict:
    started = time.monotonic()
    table = config.get("SERVICENOW_TABLE", "incident")
    if not TABLE.match(table):
        raise RuntimeError("SERVICENOW_TABLE must be a table name")
    try:
        request = check_request(event)
        result = open_case(request, table, creds_factory(), http)
        validate(schema("open_case.output"), result)
    except InvalidInput as exc:
        logs.warning("servicenow_case", outcome="invalid_input", error_type=type(exc).__name__)
        raise
    except Exception as exc:
        logs.exception("servicenow_case_failed", exc, table=table,
                       duration_ms=round((time.monotonic() - started) * 1000))
        raise
    logs.info("servicenow_case", outcome=result["status"], case_number=result["case_number"],
              correlation_id=request["correlation_id"], table=table,
              duration_ms=round((time.monotonic() - started) * 1000))
    return result


def handler(event: Any, context: Any = None) -> dict:
    return handle(event)
