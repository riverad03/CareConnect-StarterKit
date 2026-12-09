"""The ingest handler: window logic, idempotent writes, counts-only logs (fake source and S3)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from careconnect_lib.contracts import InvalidInput
from conftest import SENSITIVE
from ingest import handler

NOW = datetime(2026, 11, 17, 16, 0, tzinfo=timezone.utc)


class FakeClient:
    """Answers the details jobs API with the given conversations. Jobs have data up to `available`
    (default: after NOW, so the whole window comes from a job)."""

    def __init__(self, conversations, available="2026-11-18T00:00:00Z"):
        self.conversations, self.body, self.available = conversations, None, available

    def post(self, path, body, operation="post"):
        self.body = body
        if path.endswith("/details/query"):
            return {"conversations": self.conversations, "totalHits": len(self.conversations)}
        return {"jobId": "job-1"}

    def get(self, path, operation="get"):
        if path.endswith("/availability"):
            return {"dataAvailabilityDate": self.available}
        if path.endswith("/job-1"):
            return {"state": "FULFILLED"}
        return {"conversations": self.conversations}

    def get_participant_attributes(self, conversation_id, keys):
        # Like the real helper: only the requested keys. The planted patient_ref and summary are not requested.
        return {"careconnect.intent": "prescription_refill", "careconnect.verified": "true"}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("INSIGHTS_SOURCE", "details_jobs")
    monkeypatch.setenv("LOOKBACK_HOURS", "3")


def run(conversations, event=None):
    store, client = {}, FakeClient(conversations)
    result = handler.handle(event or {"trigger": "schedule"}, now=NOW, client=client,
                            put=lambda key, body: store.__setitem__(key, json.loads(body)))
    return result, store, client


def test_scheduled_run_fetches_the_lookback_window(conversations):
    result, store, client = run(conversations)
    assert client.body == {"interval": "2026-11-17T13:00:00.000Z/2026-11-17T16:00:00.000Z"}
    assert result["written"] == 3 and result["skipped"] == 0 and result["invalid"] == 0
    assert sorted(store) == [f"curated/dt=2026-11-17/00000000-0000-4000-8000-0000000000a{i}.json" for i in (1, 2, 3)]


def test_direct_window(conversations):
    _, _, client = run(conversations, {"start": "2026-11-17T10:00:00Z", "end": "2026-11-17T12:30:00Z"})
    assert client.body == {"interval": "2026-11-17T10:00:00.000Z/2026-11-17T12:30:00.000Z"}


@pytest.mark.parametrize("event", [
    {"start": "2026-11-17T12:00:00Z", "end": "2026-11-17T10:00:00Z"},
    {"start": "yesterday", "end": "2026-11-17T10:00:00Z"},
    {"start": "2026-11-17T12:00:00Z", "end": (NOW + timedelta(hours=1)).isoformat()},
])
def test_bad_windows_are_refused(conversations, event):
    with pytest.raises(InvalidInput):
        run(conversations, event)


def test_rerun_overwrites_instead_of_duplicating(conversations):
    store, client = {}, FakeClient(conversations)
    put = lambda key, body: store.__setitem__(key, json.loads(body))  # noqa: E731
    handler.handle({}, now=NOW, client=client, put=put)
    handler.handle({}, now=NOW + timedelta(hours=1), client=client, put=put)
    assert len(store) == 3


def test_unusable_and_invalid_rows_are_counted_not_written(conversations):
    broken = dict(conversations[0], conversationId="not-a-uuid")
    result, store, _ = run([broken, conversations[1]])
    assert result["skipped"] == 1 and result["written"] == 1 and len(store) == 1


def test_written_rows_hold_nothing_sensitive(conversations):
    _, store, _ = run(conversations)
    text = json.dumps(store)
    for value in SENSITIVE:
        assert value not in text


def test_logs_hold_counts_and_window_only(conversations, capsys):
    run(conversations)
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    [record] = [r for r in records if r.get("event") == "insights_ingest"]
    assert record["written"] == 3 and record["window_start"] == "2026-11-17T13:00:00Z"
    text = json.dumps(records)
    for value in SENSITIVE + ["prescription_refill", "red_flag"]:
        assert value not in text


def test_recent_window_comes_from_the_query_with_attributes(conversations, capsys):
    """Jobs data stops before the window (the usual case for the hourly run): the details query serves it."""
    store, client = {}, FakeClient(conversations, available="2026-11-17T04:00:00Z")
    result = handler.handle({}, now=NOW, client=client, put=lambda key, body: store.__setitem__(key, json.loads(body)))
    assert client.body["interval"] == "2026-11-17T13:00:00.000Z/2026-11-17T16:00:00.000Z" and "paging" in client.body
    assert result["written"] == 3 and result["from_query"] == 3 and result["from_jobs"] == 0
    assert {row["intent"] for row in store.values()} == {"prescription_refill"}
    text = json.dumps(store)
    for value in SENSITIVE:
        assert value not in text
    [record] = [json.loads(line) for line in capsys.readouterr().out.splitlines()
                if line.startswith("{") and '"insights_ingest"' in line]
    assert record["from_query"] == 3


def test_a_failed_job_fails_the_run_and_logs_the_type(conversations, capsys):
    class Failing(FakeClient):
        def get(self, path, operation="get"):
            return {"state": "FAILED"}

    with pytest.raises(Exception):
        handler.handle({}, now=NOW, client=Failing(conversations), put=lambda k, b: None)
    assert "insights_ingest_failed" in capsys.readouterr().out


def test_s3_put_uses_the_module_key(monkeypatch):
    boto3 = pytest.importorskip("boto3")
    from moto import mock_aws

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("LAKE_BUCKET", "test-lake")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="test-lake")
        key_arn = boto3.client("kms", region_name="us-east-1").create_key()["KeyMetadata"]["Arn"]
        monkeypatch.setenv("LAKE_KMS_KEY_ARN", key_arn)
        handler._s3_put()("curated/dt=2026-11-17/x.json", b"{}")
        head = s3.head_object(Bucket="test-lake", Key="curated/dt=2026-11-17/x.json")
        assert head["ServerSideEncryption"] == "aws:kms" and head["SSEKMSKeyId"] == key_arn
