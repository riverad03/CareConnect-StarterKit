"""Where conversations come from. One parameter (insights.source) picks the source.

    details_jobs  Genesys Cloud analytics conversation details (GA; built). Uses the details
                  jobs API for the part of the window it has data for, and the details query
                  for the rest. Works in any org whose OAuth client can read analytics
                  conversation details and conversations.
    lakehouse     Lakehouse data extraction files (GA; not built in v1). Needs the org's Lakehouse
                  data extraction product and analytics:datawarehouse:view. See design.md Section 8.

Every source yields raw conversations in the analytics details shape; mapping.curate()
turns each into a curated row, so the data lake and the queries don't depend on the source.
"""

from __future__ import annotations

import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

from .mapping import ATTRIBUTES, CUSTOMER_PURPOSES

POLL_SECONDS = 3
POLL_TIMEOUT_SECONDS = 240  # inside the function's 5-minute timeout
PAGE_SIZE = 1000            # details jobs results page
QUERY_PAGE_SIZE = 100       # details query page (the API's maximum)
QUERY_MAX_SPAN = timedelta(days=7)  # the details query's longest interval without filters
DONE = {"FULFILLED"}
FAILED = {"FAILED", "CANCELLED", "EXPIRED"}


class SourceFailed(RuntimeError):
    """The source couldn't deliver this window. Safe to log: holds the state or reason only."""


def interval(start: datetime, end: datetime) -> str:
    fmt = "%Y-%m-%dT%H:%M:%S.000Z"
    return f"{start.strftime(fmt)}/{end.strftime(fmt)}"


def _parse_time(value: Any) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise SourceFailed("details jobs availability unreadable") from None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


class DetailsJobsSource:
    """Analytics conversation details, split at the jobs API's data availability date.

    Details jobs only see conversations up to dataAvailabilityDate, which can be hours or
    a day or two behind (Genesys loads them into its own data lake first). The details query
    sees conversations straight away but leaves out participant attributes, so for that part
    the source reads the customer's careconnect.* attributes from the conversations API, one
    conversation at a time. Both parts yield the same shape, so curate() doesn't care which
    one a conversation came from. A conversation in both parts is written twice; the second
    write (from the query, the newer data) wins.
    """

    name = "details_jobs"

    def __init__(self, client: Any, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.client = client
        self.sleep = sleep
        self.clock = clock
        self.counts = {"from_jobs": 0, "from_query": 0}

    def conversations(self, start: datetime, end: datetime) -> Iterator[dict]:
        available = self.available()
        if start < available:
            for conversation in self.from_job(start, min(end, available)):
                self.counts["from_jobs"] += 1
                yield conversation
        if end > available:
            for conversation in self.from_query(max(start, available), end):
                self.counts["from_query"] += 1
                yield conversation

    def available(self) -> datetime:
        """The newest time the details jobs API has data for."""
        body = self.client.get("/api/v2/analytics/conversations/details/jobs/availability",
                               operation="get_details_availability") or {}
        if not body.get("dataAvailabilityDate"):
            raise SourceFailed("details jobs availability unknown")
        return _parse_time(body["dataAvailabilityDate"])

    # --------------------------------------------------------------- older part: details jobs

    def from_job(self, start: datetime, end: datetime) -> Iterator[dict]:
        """Create a job for the window, wait for it, then page the results by cursor."""
        job = self.client.post("/api/v2/analytics/conversations/details/jobs", {"interval": interval(start, end)},
                               operation="create_details_job")
        job_id = urllib.parse.quote(job["jobId"])
        deadline = self.clock() + POLL_TIMEOUT_SECONDS
        while True:
            state = (self.client.get(f"/api/v2/analytics/conversations/details/jobs/{job_id}",
                                     operation="get_details_job") or {}).get("state")
            if state in DONE:
                break
            if state in FAILED:
                raise SourceFailed(f"details job {state.lower()}")
            if self.clock() > deadline:
                raise SourceFailed("details job not done in time")
            self.sleep(POLL_SECONDS)
        cursor = None
        while True:
            query = {"pageSize": str(PAGE_SIZE)}
            if cursor:
                query["cursor"] = cursor
            page = self.client.get(f"/api/v2/analytics/conversations/details/jobs/{job_id}/results?"
                                   + urllib.parse.urlencode(query), operation="get_details_results") or {}
            yield from page.get("conversations") or []
            cursor = page.get("cursor")
            if not cursor:
                return

    # --------------------------------------------------------------- recent part: details query

    def from_query(self, start: datetime, end: datetime) -> Iterator[dict]:
        """Page the details query in spans of up to 7 days, adding each conversation's attributes."""
        span_start = start
        while span_start < end:
            span_end = min(end, span_start + QUERY_MAX_SPAN)
            page_number = 1
            while True:
                body = {"interval": interval(span_start, span_end), "order": "asc", "orderBy": "conversationStart",
                        "paging": {"pageSize": QUERY_PAGE_SIZE, "pageNumber": page_number}}
                page = self.client.post("/api/v2/analytics/conversations/details/query", body,
                                        operation="query_details") or {}
                conversations = page.get("conversations") or []
                for conversation in conversations:
                    yield self.with_attributes(conversation)
                if len(conversations) < QUERY_PAGE_SIZE or page_number * QUERY_PAGE_SIZE >= page.get("totalHits", 0):
                    break
                page_number += 1
            span_start = span_end

    def with_attributes(self, conversation: dict) -> dict:
        """Add the customer's careconnect.* attributes (only the keys curate() reads) to the conversation.

        The details query leaves participant attributes out. The client's helper reads the
        conversation and keeps only the requested keys, so nothing else is held in memory.
        """
        conversation_id = conversation.get("conversationId")
        if not isinstance(conversation_id, str):
            return conversation
        found = self.client.get_participant_attributes(conversation_id, ATTRIBUTES)
        for participant in conversation.get("participants") or []:
            if participant.get("purpose") in CUSTOMER_PURPOSES:
                participant["attributes"] = found
                break
        return conversation


SOURCES = {"details_jobs": DetailsJobsSource}


def make_source(name: str, client: Any) -> Any:
    if name not in SOURCES:
        # lakehouse: refused by params/capabilities.yaml and the Terraform precondition before it gets here.
        raise SourceFailed(f"source '{name}' is not built")
    return SOURCES[name](client)
