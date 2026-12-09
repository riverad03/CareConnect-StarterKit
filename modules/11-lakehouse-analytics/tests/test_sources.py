"""The details source: jobs for the part of the window they have data for, the details query for the rest
(fake Genesys client)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ingest.mapping import ATTRIBUTES
from ingest.sources import DetailsJobsSource, SourceFailed, interval, make_source

START = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)
END = datetime(2026, 11, 17, 15, 0, tzinfo=timezone.utc)
JOBS_PATH = "/api/v2/analytics/conversations/details/jobs"
QUERY_PATH = "/api/v2/analytics/conversations/details/query"


def conv(cid: str) -> dict:
    return {"conversationId": cid, "participants": [{"participantId": "p1", "purpose": "customer"},
                                                     {"participantId": "p2", "purpose": "acd"}]}


class FakeClient:
    def __init__(self, available="2026-11-17T18:00:00Z", states=(), pages=(), query_pages=(), attributes=None):
        self.available = available
        self.states, self.pages, self.query_pages = list(states), list(pages), list(query_pages)
        self.attributes = attributes or {}
        self.calls = []

    def post(self, path, body, operation="post"):
        self.calls.append(("POST", path, body))
        if path == QUERY_PATH:
            return self.query_pages.pop(0)
        return {"jobId": "job-1"}

    def get(self, path, operation="get"):
        self.calls.append(("GET", path, None))
        if path.endswith("/availability"):
            return {"dataAvailabilityDate": self.available} if self.available else {}
        if path.endswith("/job-1"):
            return {"state": self.states.pop(0)}
        return self.pages.pop(0)

    def get_participant_attributes(self, conversation_id, keys):
        self.calls.append(("ATTR", conversation_id, sorted(keys)))
        return self.attributes.get(conversation_id, {})


def run(client, start=START, end=END, clock_times=None):
    ticks = iter(clock_times or [0] * 50)
    source = DetailsJobsSource(client, sleep=lambda s: None, clock=lambda: next(ticks))
    return source, list(source.conversations(start, end))


def posts(client, path):
    return [body for m, p, body in client.calls if m == "POST" and p == path]


# ------------------------------------------------------------------ jobs only (window older than availability)

def test_waits_for_the_job_then_pages_by_cursor():
    client = FakeClient(states=["QUEUED", "PENDING", "FULFILLED"],
                        pages=[{"conversations": [{"conversationId": "a"}], "cursor": "c1"},
                               {"conversations": [{"conversationId": "b"}]}])
    source, found = run(client)
    assert [c["conversationId"] for c in found] == ["a", "b"]
    assert posts(client, JOBS_PATH) == [{"interval": "2026-11-17T12:00:00.000Z/2026-11-17T15:00:00.000Z"}]
    assert posts(client, QUERY_PATH) == []
    result_calls = [p for m, p, _ in client.calls if "/results?" in p]
    assert "cursor=c1" in result_calls[1] and "cursor" not in result_calls[0]
    assert source.counts == {"from_jobs": 2, "from_query": 0}


@pytest.mark.parametrize("state", ["FAILED", "CANCELLED", "EXPIRED"])
def test_failed_jobs_raise(state):
    with pytest.raises(SourceFailed, match=state.lower()):
        run(FakeClient(states=[state]))


def test_a_job_that_never_finishes_times_out():
    with pytest.raises(SourceFailed, match="in time"):
        run(FakeClient(states=["PENDING"] * 10), clock_times=[0, 100, 200, 300, 400])


# ------------------------------------------------------------------ query only (window newer than availability)

def test_recent_window_uses_the_query_and_adds_only_the_allowlisted_attributes():
    client = FakeClient(available="2026-11-17T04:00:00Z",
                        query_pages=[{"conversations": [conv("a"), conv("b")], "totalHits": 2}],
                        attributes={"a": {"careconnect.intent": "prescription_refill"}})
    source, found = run(client)
    assert posts(client, JOBS_PATH) == []
    (body,) = posts(client, QUERY_PATH)
    assert body["interval"] == "2026-11-17T12:00:00.000Z/2026-11-17T15:00:00.000Z"
    assert body["paging"] == {"pageSize": 100, "pageNumber": 1}
    assert found[0]["participants"][0]["attributes"] == {"careconnect.intent": "prescription_refill"}
    assert "attributes" not in found[0]["participants"][1]          # only the customer participant
    assert found[1]["participants"][0]["attributes"] == {}
    attr_calls = [c for c in client.calls if c[0] == "ATTR"]
    assert [c[1] for c in attr_calls] == ["a", "b"] and attr_calls[0][2] == sorted(ATTRIBUTES)
    assert source.counts == {"from_jobs": 0, "from_query": 2}


def test_query_pages_until_total_hits():
    full = [conv(f"c{i}") for i in range(100)]
    client = FakeClient(available="2026-11-17T04:00:00Z",
                        query_pages=[{"conversations": full, "totalHits": 130},
                                     {"conversations": [conv("last")], "totalHits": 130}])
    _, found = run(client)
    assert len(found) == 101
    assert [b["paging"]["pageNumber"] for b in posts(client, QUERY_PATH)] == [1, 2]


def test_query_spans_are_at_most_seven_days():
    start, end = datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 11, 17, tzinfo=timezone.utc)
    client = FakeClient(available="2026-10-01T00:00:00Z",
                        query_pages=[{"conversations": [], "totalHits": 0}] * 3)
    run(client, start, end)
    assert [b["interval"] for b in posts(client, QUERY_PATH)] == [
        "2026-11-01T00:00:00.000Z/2026-11-08T00:00:00.000Z",
        "2026-11-08T00:00:00.000Z/2026-11-15T00:00:00.000Z",
        "2026-11-15T00:00:00.000Z/2026-11-17T00:00:00.000Z",
    ]


# ------------------------------------------------------------------ split at the availability date

def test_window_across_availability_is_split_jobs_first_then_query():
    client = FakeClient(available="2026-11-17T13:30:00Z", states=["FULFILLED"],
                        pages=[{"conversations": [{"conversationId": "old"}]}],
                        query_pages=[{"conversations": [conv("new")], "totalHits": 1}])
    source, found = run(client)
    assert [c["conversationId"] for c in found] == ["old", "new"]
    assert posts(client, JOBS_PATH) == [{"interval": "2026-11-17T12:00:00.000Z/2026-11-17T13:30:00.000Z"}]
    assert posts(client, QUERY_PATH)[0]["interval"] == "2026-11-17T13:30:00.000Z/2026-11-17T15:00:00.000Z"
    assert source.counts == {"from_jobs": 1, "from_query": 1}


@pytest.mark.parametrize("available", [None, "not a time"])
def test_unknown_availability_raises(available):
    with pytest.raises(SourceFailed, match="availability"):
        run(FakeClient(available=available))


def test_interval_format():
    assert interval(START, END) == "2026-11-17T12:00:00.000Z/2026-11-17T15:00:00.000Z"


def test_lakehouse_is_not_built():
    with pytest.raises(SourceFailed, match="not built"):
        make_source("lakehouse", object())
    assert make_source("details_jobs", object()).name == "details_jobs"
