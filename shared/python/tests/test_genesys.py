"""Tests for shared/python/careconnect_lib/genesys.py (no network: a fake transport)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

# Load the shared source by path. In a full test run another module's vendored
# careconnect_lib (without genesys) can already be imported under that name.
_SOURCE = Path(__file__).resolve().parent.parent / "careconnect_lib" / "genesys.py"
_spec = importlib.util.spec_from_file_location("shared_careconnect_genesys", _SOURCE)
genesys = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(genesys)

OAUTH_REF = "test-genesys-oauth"  # any Secrets Manager ID; credentials are faked below


class FakeTransport:
    def __init__(self, responses):
        self.responses = list(responses)  # list of (status, headers, body) for API calls
        self.calls = []
        self.logins = 0

    def __call__(self, request):
        if "/oauth/token" in request.full_url:
            self.logins += 1
            return 200, {}, json.dumps({"access_token": f"t{self.logins}", "expires_in": 3600}).encode()
        self.calls.append((request.get_method(), request.full_url, request.data, request.headers.get("Authorization")))
        status, headers, body = self.responses.pop(0)
        return status, headers, json.dumps(body).encode() if body is not None else b""


@pytest.fixture(autouse=True)
def _clear():
    genesys.clear_token_cache()
    yield
    genesys.clear_token_cache()


def client(transport, sleeps=None):
    return genesys.GenesysClient("us-west-2", OAUTH_REF, transport=transport,
                                 credentials=lambda arn: ("id", "secret"),
                                 sleep=(sleeps.append if sleeps is not None else lambda s: None))


def test_unknown_region():
    with pytest.raises(ValueError):
        genesys.GenesysClient("mars-1", OAUTH_REF)


def test_get_uses_region_domain_and_bearer_token():
    transport = FakeTransport([(200, {}, {"ok": True})])
    assert client(transport).get("/api/v2/x") == {"ok": True}
    method, url, _, auth = transport.calls[0]
    assert (method, url, auth) == ("GET", "https://api.usw2.pure.cloud/api/v2/x", "Bearer t1")


def test_token_is_cached_across_clients():
    transport = FakeTransport([(200, {}, {}), (200, {}, {})])
    client(transport).get("/a")
    client(transport).get("/b")
    assert transport.logins == 1


def test_retries_429_with_retry_after_then_succeeds():
    sleeps = []
    transport = FakeTransport([(429, {"Retry-After": "2"}, None), (503, {}, None), (200, {}, {"n": 1})])
    assert client(transport, sleeps).get("/a") == {"n": 1}
    assert sleeps == [2.0, 1.0]


def test_401_logs_in_again_once():
    transport = FakeTransport([(401, {}, None), (200, {}, {"n": 1})])
    assert client(transport).get("/a") == {"n": 1}
    assert transport.logins == 2


def test_error_has_status_and_no_body():
    transport = FakeTransport([(400, {}, {"message": "Maya Okafor 1980-01-01"})])
    with pytest.raises(genesys.GenesysError) as info:
        client(transport).post("/a", {"x": 1}, operation="create_workitem")
    assert info.value.status == 400 and info.value.operation == "create_workitem"
    assert "Maya" not in str(info.value)


def test_gives_up_after_max_retries():
    transport = FakeTransport([(500, {}, None)] * (genesys.MAX_RETRIES + 1))
    with pytest.raises(genesys.GenesysError) as info:
        client(transport).get("/a")
    assert info.value.status == 500


def test_participant_attributes_returns_only_requested_keys_from_customer():
    conversation = {"participants": [
        {"purpose": "agent", "attributes": {"careconnect.intent": "wrong"}},
        {"purpose": "customer", "attributes": {"careconnect.intent": "i1", "careconnect.verified": "true",
                                               "careconnect.patient_ref": "pr_x", "context.firstName": "Maya"}},
    ]}
    transport = FakeTransport([(200, {}, conversation)])
    found = client(transport).get_participant_attributes("c-1", ["careconnect.intent", "careconnect.verified"])
    assert found == {"careconnect.intent": "i1", "careconnect.verified": "true"}
    assert transport.calls[0][1].endswith("/api/v2/conversations/c-1")
