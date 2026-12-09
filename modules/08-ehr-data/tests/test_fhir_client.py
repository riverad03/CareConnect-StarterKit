"""FHIR client and transports: signing, tokens, retries, and errors that never carry response bodies."""

from __future__ import annotations

import pytest
from botocore.credentials import Credentials

from ehr import fhir_client
from ehr.fhir_client import FhirClient, FhirError, HealthLakeTransport, HttpTransport
from fhir_double import BASE_URL, FhirDouble


class Recorder:
    """A `send` stand-in that records requests and replays canned responses."""

    def __init__(self, *responses):
        self.responses = list(responses) or [(200, b"{}")]
        self.requests = []

    def __call__(self, method, url, headers, body, timeout):
        self.requests.append({"method": method, "url": url, "headers": headers, "body": body, "timeout": timeout})
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(fhir_client.time, "sleep", lambda s: None)


def test_healthlake_requests_are_sigv4_signed():
    send = Recorder()
    creds = Credentials("AKIDEXAMPLE", "test-only-not-a-key")  # fake credentials
    transport = HealthLakeTransport("us-west-2", credentials=creds, send=send)
    FhirClient(BASE_URL, transport).read("Patient", "p-1")
    headers = send.requests[0]["headers"]
    assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/")
    assert "/us-west-2/healthlake/aws4_request" in headers["Authorization"]
    assert "X-Amz-Date" in headers


def test_bearer_token_added_and_cached():
    send = Recorder()
    reads = []
    transport = HttpTransport("arn:aws:secretsmanager:REGION:ACCOUNT:secret:token", read_secret=lambda arn: reads.append(arn) or "tok",
                              send=send)
    client = FhirClient(BASE_URL, transport)
    client.read("Patient", "p-1")
    client.read("Patient", "p-2")
    assert [r["headers"]["Authorization"] for r in send.requests] == ["Bearer tok", "Bearer tok"]
    assert len(reads) == 1


def test_no_token_for_public_servers():
    send = Recorder()
    FhirClient(BASE_URL, HttpTransport(send=send)).read("Patient", "p-1")
    assert "Authorization" not in send.requests[0]["headers"]


def test_read_404_is_none():
    assert FhirClient(BASE_URL, FhirDouble()).read("Patient", "missing") is None


def test_retries_once_on_throttling():
    server = FhirDouble()
    client = FhirClient(BASE_URL, server)
    client.put({"resourceType": "Patient", "id": "p-1"})
    server.fail = [429]
    assert client.read("Patient", "p-1")["id"] == "p-1"
    server.fail = [503, 503]
    with pytest.raises(FhirError) as caught:
        client.read("Patient", "p-1")
    assert caught.value.status == 503


def test_errors_never_include_the_response_body():
    server = FhirDouble()
    server.fail = [400]
    with pytest.raises(FhirError) as caught:
        FhirClient(BASE_URL, server).put({"resourceType": "Patient", "id": "p-1"})
    assert str(caught.value) == "FHIR update failed (HTTP 400)"
    assert "secret detail" not in repr(caught.value.__dict__)


def test_network_error_and_timeout():
    send = Recorder((0, b""))
    client = FhirClient(BASE_URL, HttpTransport(send=send), timeout=1.5)
    with pytest.raises(FhirError) as caught:
        client.read("Patient", "p-1")
    assert caught.value.status == 0
    assert {r["timeout"] for r in send.requests} == {1.5}


def test_search_follows_next_links_up_to_max_pages():
    server = FhirDouble()
    client = FhirClient(BASE_URL, server)
    for i in range(5):
        client.put({"resourceType": "Patient", "id": f"p-{i}"})
    assert len(list(client.search("Patient", {"_count": "2"}))) == 5
    assert len(list(client.search("Patient", {"_count": "2"}, max_pages=2))) == 4


def test_ids_are_url_quoted():
    send = Recorder((404, b""))
    FhirClient(BASE_URL, HttpTransport(send=send)).read("Patient", "a/../b")
    assert send.requests[0]["url"] == f"{BASE_URL}/Patient/a%2F..%2Fb"


def test_https_required():
    with pytest.raises(ValueError):
        FhirClient("http://fhir.test/r4", FhirDouble())
