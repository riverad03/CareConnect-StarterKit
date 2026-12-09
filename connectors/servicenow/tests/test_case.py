"""The ServiceNow connector with faked HTTP: request mapping, auth, de-duplication, refusals, safe logs."""

from __future__ import annotations

import base64
import io
import json
import urllib.error
import urllib.parse

import pytest

from careconnect_lib.contracts import InvalidInput
from servicenow_case import handler as sn

CREDS = {"instance_url": "https://dev00000.service-now.com", "username": "careconnect.demo", "password": "not-a-real-password"}
REQUEST = {
    "correlation_id": "0123456789abcdef0123456789abcdef",
    "case_label": "Benefits case (demo stand-in)",
    "procedure": "a test scan",
    "plan": "Test Plan A",
    "determination": "required",
    "conversation_id": "00000000-0000-4000-8000-000000000000",
}


class FakeServiceNow:
    """Records Table API calls; GET finds `existing`, POST returns a new number."""

    def __init__(self, existing=None, number="INC0010042"):
        self.existing, self.number, self.calls = existing, number, []

    def __call__(self, method, url, creds, body=None):
        self.calls.append((method, url, body))
        if method == "GET":
            return {"result": [{"number": self.existing}] if self.existing else []}
        return {"result": {"number": self.number}}


def run(request=REQUEST, fake=None, table="incident", monkeypatch=None):
    fake = fake or FakeServiceNow()
    if monkeypatch:
        monkeypatch.setenv("SERVICENOW_TABLE", table)
    return sn.handle(request, creds_factory=lambda: CREDS, http=fake), fake


def test_opens_a_record_with_labels_only(monkeypatch):
    result, fake = run(monkeypatch=monkeypatch)
    assert result == {"status": "created", "case_number": "INC0010042"}
    (get_method, get_url, _), (post_method, post_url, body) = fake.calls
    assert get_method == "GET" and post_method == "POST"
    assert post_url == "https://dev00000.service-now.com/api/now/table/incident?sysparm_fields=number"
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(get_url).query)
    assert query["sysparm_query"] == ["correlation_id=0123456789abcdef0123456789abcdef"]
    assert set(body) == {"short_description", "description", "correlation_id", "correlation_display"}
    assert body["short_description"] == "Benefits case (demo stand-in): a test scan"
    assert "Test Plan A" in body["description"] and "required" in body["description"]
    assert "synthetic data" in body["description"]
    assert body["correlation_id"] == REQUEST["correlation_id"]


def test_a_retried_confirmation_finds_the_same_record(monkeypatch):
    result, fake = run(fake=FakeServiceNow(existing="INC0010001"), monkeypatch=monkeypatch)
    assert result == {"status": "existing", "case_number": "INC0010001"}
    assert [c[0] for c in fake.calls] == ["GET"]


def test_case_table_is_configurable(monkeypatch):
    _, fake = run(table="sn_customerservice_case", monkeypatch=monkeypatch)
    assert "/api/now/table/sn_customerservice_case?" in fake.calls[1][1]


@pytest.mark.parametrize("field, value", [
    ("procedure", "MRI for patient born 1970-05-06"),
    ("procedure", "MRI, call 555 010 0001"),
    ("case_label", "Case for pr_EXAMPLE-patient-ref-0000"),
    ("plan", "Plan of someone@example.com"),
    ("procedure", "MRI on 5/6/1970"),
])
def test_identifier_looking_text_is_refused(monkeypatch, field, value):
    fake = FakeServiceNow()
    with pytest.raises(InvalidInput):
        run(request={**REQUEST, field: value}, fake=fake, monkeypatch=monkeypatch)
    assert fake.calls == []


@pytest.mark.parametrize("extra", [{"patient_ref": "pr_EXAMPLE-patient-ref-000000000000"}, {"name": "Someone"}])
def test_extra_fields_are_refused(monkeypatch, extra):
    fake = FakeServiceNow()
    with pytest.raises(InvalidInput):
        run(request={**REQUEST, **extra}, fake=fake, monkeypatch=monkeypatch)
    assert fake.calls == []


def test_no_number_from_servicenow_fails(monkeypatch):
    class NoNumber(FakeServiceNow):
        def __call__(self, method, url, creds, body=None):
            return {"result": []} if method == "GET" else {"result": {}}

    with pytest.raises(sn.ServiceNowError):
        run(fake=NoNumber(), monkeypatch=monkeypatch)


def test_logs_have_ids_and_outcomes_only(monkeypatch, capsys):
    run(monkeypatch=monkeypatch)
    out = capsys.readouterr().out
    record = next(json.loads(line) for line in out.splitlines() if '"servicenow_case"' in line)
    assert record["outcome"] == "created" and record["case_number"] == "INC0010042"
    for value in ("a test scan", "Test Plan A", "careconnect.demo", "not-a-real-password", "Benefits case"):
        assert value not in out


# ----------------------------------------------------------------- the HTTP call itself

class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_send_uses_basic_auth_over_https(monkeypatch):
    sent = {}

    def fake_urlopen(request, timeout):
        sent.update(url=request.full_url, method=request.get_method(), timeout=timeout,
                    headers={k.lower(): v for k, v in request.header_items()}, body=request.data)
        return Response(b'{"result": {"number": "INC1"}}')

    monkeypatch.setattr(sn.urllib.request, "urlopen", fake_urlopen)
    assert sn.send("POST", "https://dev00000.service-now.com/api/now/table/incident", CREDS, {"a": 1}) == {"result": {"number": "INC1"}}
    expected = base64.b64encode(b"careconnect.demo:not-a-real-password").decode()
    assert sent["headers"]["authorization"] == f"Basic {expected}"
    assert sent["method"] == "POST" and json.loads(sent["body"]) == {"a": 1}
    assert sent["timeout"] == sn.HTTP_TIMEOUT_SECONDS


def test_http_errors_report_the_status_only(monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(b"secret detail"))

    monkeypatch.setattr(sn.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(sn.ServiceNowError, match="^ServiceNow returned HTTP 401$"):
        sn.send("GET", "https://dev00000.service-now.com/api/now/table/incident", CREDS)


@pytest.mark.parametrize("url", ["http://dev00000.service-now.com", "https://evil.example.com", "https://dev00000.service-now.com.evil.example"])
def test_secret_must_point_at_a_service_now_instance(monkeypatch, url):
    class Secrets:
        def get_secret_value(self, SecretId):
            return {"SecretString": json.dumps({**CREDS, "instance_url": url})}

    import boto3

    monkeypatch.setattr(boto3, "client", lambda name: Secrets())
    monkeypatch.setenv("SERVICENOW_SECRET_ARN", "test-secret")
    sn.credentials.cache_clear()
    with pytest.raises(RuntimeError, match="instance_url"):
        sn.credentials()
    sn.credentials.cache_clear()
