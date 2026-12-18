"""The review store (spec 04-evidence-investigation, task 4.1; T10, T12).
One set of tests for the in-memory store and for DynamoDB on moto. Self-contained (E2).
"""
from __future__ import annotations
import threading
from datetime import datetime, timedelta, timezone
import boto3
import pytest
from moto import mock_aws
from investigation.reviews import ACTIONS, DynamoReviewStore, MemoryReviewStore, StaleReview, check_decision
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
TASK = "tsk_" + "B" * 32
USER = "11111111-2222-4333-8444-555555555555"
OTHER_USER = "99999999-2222-4333-8444-555555555555"
@pytest.fixture(params=["memory", "dynamodb"])
def reviews(request, monkeypatch):
    if request.param == "memory":
        yield MemoryReviewStore()
        return
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(TableName="investigation", BillingMode="PAY_PER_REQUEST",
                            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}])
        yield DynamoReviewStore("investigation", client)
def make(reviews, task=TASK, user=USER, evidence_hash="h1", now=NOW, **kw):
    return reviews.create(task_id=task, assigned_to=user, criterion_id="fact_one", policy_version="v1.abc", candidate="supports_true",
                          evidence_hash=evidence_hash, verifier_status="supported", now=now, ttl_seconds=3600, **kw)
def decide(reviews, review, action="accept_value", value="true", user=USER, **kw):
    return reviews.decide(review.task_id, expected_version=review.version, action=action, value=value, reviewer_id=user, now=NOW, **kw)
# ------------------------------------------------------------------ create
def test_create_makes_a_pending_review(reviews):
    review = make(reviews)
    assert (review.version, review.status, review.assigned_to, review.candidate, review.verifier_status) == (1, "pending", USER, "supports_true", "supported")
    assert review.expires_at == int(NOW.timestamp()) + 3600 and review.created_at == "2026-10-27T14:00:00Z"
    assert (review.decision_action, review.decision_value, review.decided_by) == (None, None, None)
    assert reviews.get(TASK) == review
def test_a_duplicate_create_returns_the_review_that_exists(reviews):
    first = make(reviews)
    assert make(reviews, user=OTHER_USER, evidence_hash="different") == first
def test_simultaneous_creates_make_one_review(reviews):
    found = []
    threads = [threading.Thread(target=lambda: found.append(make(reviews))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert {(r.version, r.status) for r in found} == {(1, "pending")}
def test_a_missing_review(reviews):
    assert reviews.get("tsk_" + "Z" * 32) is None
    with pytest.raises(StaleReview):
        reviews.decide("tsk_" + "Z" * 32, expected_version=1, action="defer", value=None, reviewer_id=USER, now=NOW)
# ------------------------------------------------------------------ a value only comes from accept_value (T12)
@pytest.mark.parametrize("value", ["true", "false"])
def test_accepting_stores_the_value_who_and_when(reviews, value):
    decided = decide(reviews, make(reviews), value=value)
    assert (decided.version, decided.status, decided.decision_action, decided.decision_value, decided.decided_by, decided.decided_at) == (
        2, "decided", "accept_value", value, USER, "2026-10-27T14:00:00Z")
    assert reviews.get(TASK) == decided
@pytest.mark.parametrize("action", ["reject_candidate", "request_information", "defer"])
def test_the_other_actions_never_store_a_value(reviews, action):
    decided = decide(reviews, make(reviews), action=action, value=None)
    assert (decided.status, decided.decision_action, decided.decision_value) == ("decided", action, None)
@pytest.mark.parametrize("action,value", [("reject_candidate", "false"), ("reject_candidate", "true"), ("defer", "false"),
                                          ("request_information", "true"), ("accept_value", None), ("accept_value", "yes"),
                                          ("accept_value", ""), ("approve", None), ("", None)])
def test_a_value_with_the_wrong_action_is_refused_and_nothing_is_written(reviews, action, value):
    review = make(reviews)
    with pytest.raises(ValueError):
        decide(reviews, review, action=action, value=value)
    assert reviews.get(TASK) == review
def test_check_decision_is_the_one_rule():
    for action in ACTIONS:
        check_decision(action, "true" if action == "accept_value" else None)
# ------------------------------------------------------------------ one winner (T10)
def test_a_decision_on_a_stale_version_loses(reviews):
    review = make(reviews)
    with pytest.raises(StaleReview):
        reviews.decide(TASK, expected_version=review.version + 1, action="defer", value=None, reviewer_id=USER, now=NOW)
    assert reviews.get(TASK) == review
def test_a_repeated_approval_changes_nothing(reviews):
    review = make(reviews)
    first = decide(reviews, review)
    with pytest.raises(StaleReview):
        decide(reviews, review)                                                       # the same version, again
    with pytest.raises(StaleReview):
        decide(reviews, first, value="false")                                          # the new version, but it isn't pending any more
    assert reviews.get(TASK) == first and first.decision_value == "true"
def test_racing_decisions_have_exactly_one_winner(reviews):
    review = make(reviews)
    outcomes = []
    def attempt(action, value):
        try:
            outcomes.append(("won", decide(reviews, review, action=action, value=value)))
        except StaleReview:
            outcomes.append(("lost", None))
    plan = [("accept_value", "true"), ("accept_value", "false"), ("defer", None), ("reject_candidate", None)] * 2
    threads = [threading.Thread(target=attempt, args=p) for p in plan]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(o[0] for o in outcomes) == ["lost"] * 7 + ["won"]
    winner = next(o[1] for o in outcomes if o[0] == "won")
    assert reviews.get(TASK) == winner
# ------------------------------------------------------------------ invalidation and a new review
def test_a_review_can_be_invalidated_pending_or_decided_and_then_nothing_applies_to_it(reviews):
    pending = make(reviews)
    invalid = reviews.invalidate(TASK, expected_version=pending.version, reason_code="evidence_stale", now=NOW)
    assert (invalid.status, invalid.version, invalid.invalid_reason) == ("invalidated", 2, "evidence_stale")
    with pytest.raises(StaleReview):
        reviews.decide(TASK, expected_version=2, action="defer", value=None, reviewer_id=USER, now=NOW)
    reviews2 = make(reviews, task="tsk_" + "C" * 32)
    decided = decide(reviews, reviews2)
    assert reviews.invalidate(reviews2.task_id, expected_version=decided.version, reason_code="policy_changed", now=NOW).status == "invalidated"
def test_invalidating_with_a_stale_version_loses(reviews):
    review = make(reviews)
    with pytest.raises(StaleReview):
        reviews.invalidate(TASK, expected_version=review.version + 5, reason_code="x_y", now=NOW)
    assert reviews.get(TASK).status == "pending"
def test_a_new_review_after_invalidation_starts_clean_and_the_old_decision_cannot_come_back(reviews):
    first = make(reviews)
    decided = decide(reviews, first)
    reviews.invalidate(TASK, expected_version=decided.version, reason_code="evidence_stale", now=NOW)
    fresh = make(reviews, user=OTHER_USER, evidence_hash="h2")
    assert (fresh.version, fresh.status, fresh.assigned_to, fresh.evidence_hash) == (4, "pending", OTHER_USER, "h2")
    assert (fresh.decision_action, fresh.decision_value, fresh.decided_by, fresh.invalid_reason) == (None, None, None, None)
    for old in (first.version, decided.version, 3):
        with pytest.raises(StaleReview):
            reviews.decide(TASK, expected_version=old, action="accept_value", value="true", reviewer_id=USER, now=NOW)
    assert reviews.get(TASK) == fresh
def test_a_decided_review_is_not_replaced_by_a_new_create(reviews):
    decided = decide(reviews, make(reviews))
    assert make(reviews, evidence_hash="h2") == decided
# ------------------------------------------------------------------ assignment and listing
def test_assigning_moves_the_review_and_makes_older_versions_stale(reviews):
    review = make(reviews, user=None)
    assert review.assigned_to is None
    assigned = reviews.assign(TASK, expected_version=review.version, assigned_to=USER)
    assert (assigned.assigned_to, assigned.version) == (USER, 2)
    with pytest.raises(StaleReview):
        decide(reviews, review)                                                       # decided on what it saw before the assignment
def test_only_pending_reviews_are_listed_for_their_assignee(reviews):
    make(reviews, task="tsk_" + "1" * 32)
    done = make(reviews, task="tsk_" + "2" * 32)
    decide(reviews, done)
    make(reviews, task="tsk_" + "3" * 32, user=OTHER_USER)
    gone = make(reviews, task="tsk_" + "4" * 32)
    reviews.invalidate(gone.task_id, expected_version=gone.version, reason_code="x_y", now=NOW)
    assert [r.task_id for r in reviews.list_assigned(USER)] == ["tsk_" + "1" * 32]
    assert [r.task_id for r in reviews.list_assigned(OTHER_USER)] == ["tsk_" + "3" * 32]
    assert reviews.list_assigned("nobody") == []
