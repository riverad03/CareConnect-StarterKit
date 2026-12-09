"""An in-memory FHIR R4 server for tests, used as a FhirClient transport.

Supports what the backends use: read, PUT with a client ID, DELETE, and
search by `patient`, `_id` and `_tag` with `_count` paging through `next`
links. `fail` queues HTTP statuses to return for the next requests
(`fail_put` for the next PUTs only), to exercise retries and partial failures.
"""

from __future__ import annotations

import json
import urllib.parse
from typing import Optional

BASE_URL = "https://fhir.test/r4"


def _refs(resource: dict) -> list[str]:
    refs = [(resource.get(key) or {}).get("reference") for key in ("subject", "patient", "beneficiary", "for")]
    refs += [(p.get("actor") or {}).get("reference") for p in resource.get("participant", []) if isinstance(p, dict)]
    return [r for r in refs if r]


def _all_refs(node) -> list[str]:
    """Every relative reference (Type/id) anywhere in a resource."""
    if isinstance(node, dict):
        found = []
        for key, value in node.items():
            if key == "reference" and isinstance(value, str) and "/" in value and "://" not in value:
                found.append(value)
            else:
                found += _all_refs(value)
        return found
    if isinstance(node, list):
        return [ref for item in node for ref in _all_refs(item)]
    return []


class FhirDouble:
    def __init__(self, base_url: str = BASE_URL):
        self.base_url = base_url.rstrip("/")
        self.store: dict[tuple[str, str], dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.headers: list[dict] = []
        self.fail: list[int] = []
        self.fail_put: list[int] = []  # like `fail`, but only for PUT requests
        self.strict = True  # reject references to resources that don't exist (HAPI does)

    def __call__(self, method: str, url: str, headers: dict, body: Optional[bytes], timeout: float) -> tuple[int, bytes]:
        assert url.startswith(self.base_url + "/"), "request outside the FHIR base URL"
        self.calls.append((method, url))
        self.headers.append(dict(headers))
        if self.fail or (method == "PUT" and self.fail_put):
            queue = self.fail if self.fail else self.fail_put
            return queue.pop(0), b'{"resourceType":"OperationOutcome","issue":[{"diagnostics":"secret detail"}]}'
        parsed = urllib.parse.urlsplit(url[len(self.base_url) + 1:])
        parts = [urllib.parse.unquote(p) for p in parsed.path.split("/")]
        query = dict(urllib.parse.parse_qsl(parsed.query))
        if method == "PUT" and len(parts) == 2:
            resource = json.loads(body)
            if resource.get("id") != parts[1] or resource.get("resourceType") != parts[0]:
                return 400, b""
            # Like HAPI: every relative reference must point at an existing resource.
            if self.strict and any(tuple(ref.split("/", 1)) not in self.store for ref in _all_refs(resource)):
                return 400, b""
            created = (parts[0], parts[1]) not in self.store
            self.store[(parts[0], parts[1])] = resource
            return (201 if created else 200), json.dumps(resource).encode()
        if method == "GET" and len(parts) == 2:
            found = self.store.get((parts[0], parts[1]))
            return (200, json.dumps(found).encode()) if found else (404, b"")
        if method == "DELETE" and len(parts) == 2:
            self.store.pop((parts[0], parts[1]), None)
            return 200, b""
        if method == "GET" and len(parts) == 1:
            return 200, json.dumps(self._search(parts[0], query)).encode()
        return 400, b""

    def _search(self, rtype: str, query: dict) -> dict:
        matches = [r for (t, _), r in sorted(self.store.items()) if t == rtype]
        if "_id" in query:
            matches = [r for r in matches if r["id"] == query["_id"]]
        if "patient" in query:
            matches = [r for r in matches if f"Patient/{query['patient']}" in _refs(r)]
        if "_tag" in query:
            system, _, code = query["_tag"].partition("|")
            matches = [r for r in matches
                       if any(t.get("system") == system and t.get("code") == code for t in r.get("meta", {}).get("tag", []))]
        count = int(query.get("_count", "20"))
        offset = int(query.get("_offset", "0"))
        page = matches[offset:offset + count]
        bundle = {"resourceType": "Bundle", "type": "searchset", "entry": [{"resource": r} for r in page], "link": []}
        if offset + count < len(matches):
            nxt = {**query, "_offset": str(offset + count)}
            bundle["link"].append({"relation": "next", "url": f"{self.base_url}/{rtype}?{urllib.parse.urlencode(nxt)}"})
        return bundle

    def of_type(self, rtype: str) -> list[dict]:
        return [r for (t, _), r in self.store.items() if t == rtype]
