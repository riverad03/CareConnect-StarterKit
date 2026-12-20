"""The review API (spec 04-evidence-investigation, tasks 4.1 and 4.2; T08, T10, T12).
Most tests are refusals: no token, the wrong role, someone else's review, a made-up task ID, a replayed or stale
decision, an expired review, a revoked role. Each checks that nothing was written and nothing leaked. Fictional text.
Self-contained (E2).
"""
from __future__ import annotations
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest
from careconnect_lib.contracts import validate
from fakes import FakeRoleLookup
from investigation.documents import MemoryPacketStore
from investigation.review_api import MemoryAudit, ReviewApi, ReviewDenied, task_ref
from investigation.reviews import MemoryReviewStore
from investigation.schemas import schema
from investigation.store import MemoryTaskStore
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
ROLE = "CareConnect PA Reviewer (demo)"
NURSE, OTHER_NURSE, AGENT = ("11111111-2222-4333-8444-555555555555", "99999999-2222-4333-8444-555555555555", "77777777-2222-4333-8444-555555555555")
QUOTE = "Imaging confirms degenerative joint disease of the right knee."
RATIONALE = "The specialist's note confirms the diagnosis."
SRC = Path(__file__).resolve().parent.parent / "src" / "investigation"
class World:
    def __init__(self, assigned=None, state="REVIEW_PENDING", record=True):
        self.tasks, self.reviews, self.packets = MemoryTaskStore(), MemoryReviewStore(), MemoryPacketStore()
        self.roles = FakeRoleLookup({"nurse-token-1": (NURSE, {ROLE}), "other-token-2": (OTHER_NURSE, {ROLE}), "agent-token-3": (AGENT, {"Agent"})})
        self.audit, self.hooked, self.now = MemoryAudit(), [], NOW
        task, _ = self.tasks.create(tenant="demo", subject_key="sk_" + "0123456789abcdef" * 2, procedure_id="scan", plan_id="plan_b",
                                    criterion_id="fact_one", policy_version="v1.abc", now=NOW, ttl_seconds=86400)
        for to in ("CHECKED", "QUEUED", "INVESTIGATING", "VALIDATING", "VERIFYING", "REVIEW_PENDING"):
            task = self.tasks.update(task.task_id, expected_version=task.version, expected_state=task.state, to_state=to, reason_code="step", now=NOW)
            if to == state:
                break
        self.task = task
        self.review = self.reviews.create(task_id=task.task_id, assigned_to=assigned, criterion_id="fact_one", policy_version="v1.abc",
                                          candidate="supports_true", evidence_hash="h1", verifier_status="supported", now=NOW, ttl_seconds=3600)
        if record:
            self.packets.put_record("evidence", task.task_id, {
                "evidence": [{"id": "e1", "side": "support", "document": "ortho_note_p1", "version": 1, "passage": "p2", "start": 24, "end": 85,
                              "source_type": "specialist_note", "date": "2026-08-20", "passage_text": QUOTE, "quote": QUOTE,
                              "interpretation": "Confirms the condition."}],
                "gaps": [], "verifier": {"status": "supported", "findings": [{"evidence": "e1", "status": "supported", "flags": []}]}})
    def api(self):
        return ReviewApi(reviews=self.reviews, tasks=self.tasks, packets=self.packets, roles=self.roles, reviewer_role=ROLE, ai_label="AI-generated:",
                         clock=lambda: self.now, audit=self.audit, after_decision=self.hooked.append)
def accept(version=1, **change):
    return {"action": "accept_value", "value": "true", "rationale": RATIONALE, "expected_version": version, **change}
def denied(call, code):
    with pytest.raises(ReviewDenied) as error:
        call()
    assert error.value.code == code and str(error.value) == code               # a fixed word, and nothing else
def unchanged(w):
    assert w.reviews.get(w.task.task_id) == w.review and w.packets.get_record("review", w.task.task_id) is None and w.hooked == []
# ------------------------------------------------------------------ the good path
def test_a_reviewer_sees_the_open_reviews_and_the_evidence_in_context():
    w = World()
    api = w.api()
    (item,) = api.list_open("nurse-token-1")
    assert (item["task_id"], item["criterion_id"], item["candidate"], item["review_version"], item["verifier_status"]) == (
        w.task.task_id, "fact_one", "supports_true", 1, "supported")
    view = api.view("nurse-token-1", w.task.task_id)
    validate(schema("review_view"), view)
    assert view["evidence"][0]["quote"] == QUOTE and view["verifier"]["status"] == "supported" and view["review_version"] == 1
    assert view["ai_label"] == "AI-generated:" and view["policy_version"] == "v1.abc"
def test_the_view_masks_the_task_and_names_no_patient():
    w = World()
    view = w.api().view("nurse-token-1", w.task.task_id)
    assert view["task_ref"] == task_ref(w.task.task_id) and view["task_ref"] != w.task.task_id and w.task.task_id not in json.dumps(view)
    shown = json.dumps(view)
    assert w.tasks.get(w.task.task_id).subject_key not in shown                      # the stable patient key
    assert not re.search(r"(?<![a-z])sk_[0-9a-f]{32}|(?<![a-z])pr_[A-Za-z0-9_-]{32}", shown)    # no subject key or patient reference by shape
    for private in ("subject", "patient_ref", "demo"):
        assert private not in shown
def test_accepting_records_the_decision_and_the_rationale_in_protected_storage_only(capsys):
    w = World()
    result = w.api().decide("nurse-token-1", w.task.task_id, accept())
    assert result == {"status": "recorded", "review_version": 2}
    stored = w.reviews.get(w.task.task_id)
    assert (stored.status, stored.decision_action, stored.decision_value, stored.decided_by, stored.decided_at) == (
        "decided", "accept_value", "true", NURSE, "2026-10-27T14:00:00Z")
    assert w.packets.get_record("review", w.task.task_id)["decisions"] == [
        {"review_version": 1, "reviewer_id": NURSE, "at": "2026-10-27T14:00:00Z", "action": "accept_value", "value": "true", "rationale": RATIONALE}]
    assert w.hooked == [w.task.task_id]
    assert RATIONALE not in json.dumps(w.audit.entries) and RATIONALE not in capsys.readouterr().out
    assert w.audit.entries[-1] == {"action": "accept_value", "outcome": "ok", "task_id": w.task.task_id, "reviewer_id": NURSE, "review_version": 2}
@pytest.mark.parametrize("decision", [{"action": "reject_candidate"}, {"action": "defer"}, {"action": "request_information", "rationale": "Need the imaging."},
                                      {"action": "reject_candidate", "rationale": "The note is about the other knee."}])
def test_the_other_actions_record_no_fact_value(decision):
    w = World()
    w.api().decide("nurse-token-1", w.task.task_id, {**decision, "expected_version": 1})
    stored = w.reviews.get(w.task.task_id)
    assert stored.status == "decided" and stored.decision_value is None and stored.decision_action == decision["action"]
    assert w.hooked == [w.task.task_id]
def test_a_negative_can_be_accepted_and_is_recorded_as_false():
    w = World()
    w.api().decide("nurse-token-1", w.task.task_id, accept(value="false"))
    assert w.reviews.get(w.task.task_id).decision_value == "false"
# ------------------------------------------------------------------ who may do anything (T08)
@pytest.mark.parametrize("token", [None, "", "wrong-token", "other", 7, "nurse-token-1 ", "NURSE-TOKEN-1"])
def test_no_token_or_a_bad_one_gets_nothing_from_any_call(token):
    w = World()
    api = w.api()
    for call in (lambda: api.list_open(token), lambda: api.view(token, w.task.task_id), lambda: api.decide(token, w.task.task_id, accept())):
        denied(call, "unauthenticated")
    unchanged(w)
def test_a_caller_without_the_reviewer_role_is_forbidden_on_every_call():
    w = World()
    api = w.api()
    for call in (lambda: api.list_open("agent-token-3"), lambda: api.view("agent-token-3", w.task.task_id),
                 lambda: api.decide("agent-token-3", w.task.task_id, accept())):
        denied(call, "forbidden")
    unchanged(w)
def test_any_holder_of_the_role_can_list_view_and_decide_with_no_assignment():
    for assigned in (None, NURSE, OTHER_NURSE):                                            # the field is ignored: the review belongs to the queue
        for token, user in (("nurse-token-1", NURSE), ("other-token-2", OTHER_NURSE)):
            w = World(assigned=assigned)
            api = w.api()
            assert [i["task_id"] for i in api.list_open(token)] == [w.task.task_id]
            assert api.view(token, w.task.task_id)["review_version"] == 1
            api.decide(token, w.task.task_id, accept())
            assert w.reviews.get(w.task.task_id).decided_by == user                       # the deciding user's ID is kept
            assert w.packets.get_record("review", w.task.task_id)["decisions"][0]["reviewer_id"] == user
def test_a_review_is_created_unassigned_by_the_pipeline_wiring_and_listed_for_everyone_with_the_role():
    w = World()
    assert w.review.assigned_to is None
    api = w.api()
    assert api.list_open("nurse-token-1") == api.list_open("other-token-2") != []
def test_a_user_without_the_role_is_refused_and_sees_nothing_listed():
    w = World()
    api = w.api()
    denied(lambda: api.list_open("agent-token-3"), "forbidden")
    denied(lambda: api.view("agent-token-3", w.task.task_id), "forbidden")
    denied(lambda: api.decide("agent-token-3", w.task.task_id, accept()), "forbidden")
    unchanged(w)
def test_two_reviewers_racing_on_one_version_give_exactly_one_winner():
    w = World()
    api = w.api()
    api.decide("nurse-token-1", w.task.task_id, accept())
    denied(lambda: api.decide("other-token-2", w.task.task_id, accept(value="false")), "stale_review")
    stored = w.reviews.get(w.task.task_id)
    assert (stored.decided_by, stored.decision_value) == (NURSE, "true") and w.hooked == [w.task.task_id]
    assert len(w.packets.get_record("review", w.task.task_id)["decisions"]) == 1
def test_a_review_that_is_not_there_looks_the_same_for_everyone():
    w = World()
    api = w.api()
    for token in ("nurse-token-1", "other-token-2"):
        denied(lambda: api.view(token, "tsk_" + "Z" * 32), "not_found")
@pytest.mark.parametrize("task_id", [None, 7, "", "x", "tsk_short", "../tsk_" + "A" * 32, "tsk_" + "Z" * 32, ["tsk_" + "A" * 32]])
def test_a_made_up_task_id_finds_nothing(task_id):
    w = World()
    api = w.api()
    denied(lambda: api.view("nurse-token-1", task_id), "not_found")
    denied(lambda: api.decide("nurse-token-1", task_id, accept()), "not_found")
def test_a_task_id_alone_is_not_enough():
    """The ID is a handle, not a credential: with it and no token, or the wrong person's token, there is nothing."""
    w = World()
    api = w.api()
    denied(lambda: api.view(None, w.task.task_id), "unauthenticated")
    denied(lambda: api.view("agent-token-3", w.task.task_id), "forbidden")
def test_a_role_revoked_in_genesys_stops_working_on_the_next_call():
    w = World()
    api = w.api()
    api.view("nurse-token-1", w.task.task_id)
    w.roles.current[NURSE] = frozenset()                                       # an admin removes the role
    denied(lambda: api.view("nurse-token-1", w.task.task_id), "forbidden")
    denied(lambda: api.decide("nurse-token-1", w.task.task_id, accept()), "forbidden")
    assert w.roles.resolved >= 3                                               # asked every time: no call trusted an earlier answer
def test_every_denial_is_recorded_by_id_without_content():
    w = World()
    api = w.api()
    for call in (lambda: api.view(None, w.task.task_id), lambda: api.view("agent-token-3", w.task.task_id), lambda: api.view("nurse-token-1", "tsk_" + "Z" * 32),
                 lambda: api.decide("nurse-token-1", w.task.task_id, {"action": "defer"})):
        with pytest.raises(ReviewDenied):
            call()
    assert [(e["action"], e["outcome"], e["code"]) for e in w.audit.entries] == [
        ("view", "denied", "unauthenticated"), ("view", "denied", "forbidden"), ("view", "denied", "not_found"), ("decide", "denied", "invalid_decision")]
    assert [e["reviewer_id"] for e in w.audit.entries] == [None, AGENT, NURSE, NURSE]
    assert QUOTE not in json.dumps(w.audit.entries)
def test_a_made_up_task_id_is_not_written_to_the_audit_log():
    w = World()
    with pytest.raises(ReviewDenied):
        w.api().view("nurse-token-1", "../../etc/passwd")
    assert w.audit.entries[-1]["task_id"] is None
# ------------------------------------------------------------------ the decision's own rules (T12)
@pytest.mark.parametrize("decision", [
    None, "accept", [], {}, {"action": "accept_value"}, {"action": "accept_value", "expected_version": 1},
    {"action": "accept_value", "value": "true", "expected_version": 1},                      # no rationale
    {"action": "accept_value", "value": "true", "rationale": "", "expected_version": 1},
    {"action": "accept_value", "rationale": "x", "expected_version": 1},                     # no value
    {"action": "accept_value", "value": "yes", "rationale": "x", "expected_version": 1},
    {"action": "reject_candidate", "value": "false", "expected_version": 1},                 # a value with a rejection
    {"action": "defer", "value": "true", "expected_version": 1},
    {"action": "request_information", "value": "false", "expected_version": 1},
    {"action": "approve", "expected_version": 1}, {"action": "defer"},
    {"action": "defer", "expected_version": 1, "determination": "not_required"},
    {"action": "defer", "expected_version": "1"}, {"action": "defer", "expected_version": True},
    {"action": "accept_value", "value": "true", "rationale": "x" * 501, "expected_version": 1},
], ids=lambda d: str(d)[:40])
def test_a_decision_that_breaks_the_rules_is_refused_and_nothing_is_written(decision):
    w = World()
    denied(lambda: w.api().decide("nurse-token-1", w.task.task_id, decision), "invalid_decision")
    unchanged(w)
def test_rejecting_evidence_is_not_a_negative_fact():
    w = World()
    w.api().decide("nurse-token-1", w.task.task_id, {"action": "reject_candidate", "expected_version": 1})
    stored = w.reviews.get(w.task.task_id)
    assert stored.decision_value is None and stored.decision_action == "reject_candidate"
# ------------------------------------------------------------------ one decision, on what the reviewer saw (T10)
def test_a_repeated_approval_is_one_decision():
    w = World()
    api = w.api()
    api.decide("nurse-token-1", w.task.task_id, accept())
    denied(lambda: api.decide("nurse-token-1", w.task.task_id, accept()), "stale_review")
    denied(lambda: api.decide("nurse-token-1", w.task.task_id, accept(version=2, value="false")), "stale_review")
    assert w.reviews.get(w.task.task_id).decision_value == "true"
    assert len(w.packets.get_record("review", w.task.task_id)["decisions"]) == 1 and w.hooked == [w.task.task_id]
def test_a_decision_on_a_version_the_reviewer_did_not_see_is_refused():
    w = World()
    w.reviews.assign(w.task.task_id, expected_version=1, assigned_to=NURSE)                 # the review changed under them (now version 2)
    denied(lambda: w.api().decide("nurse-token-1", w.task.task_id, accept(version=1)), "stale_review")
    assert w.reviews.get(w.task.task_id).status == "pending" and w.hooked == []
def test_a_task_that_is_not_waiting_for_review_cannot_be_decided_or_viewed():
    w = World(state="VERIFYING")
    api = w.api()
    denied(lambda: api.decide("nurse-token-1", w.task.task_id, accept()), "wrong_state")
    denied(lambda: api.view("nurse-token-1", w.task.task_id), "wrong_state")
    assert api.list_open("nurse-token-1") == []
def test_a_review_past_its_time_limit_cannot_be_decided():
    w = World()
    w.now = NOW + timedelta(seconds=3601)
    denied(lambda: w.api().decide("nurse-token-1", w.task.task_id, accept()), "expired")
    unchanged(w)
def test_the_last_second_still_counts():
    w = World()
    w.now = NOW + timedelta(seconds=3600)
    assert w.api().decide("nurse-token-1", w.task.task_id, accept())["status"] == "recorded"
def test_a_review_with_no_evidence_snapshot_cannot_be_viewed():
    w = World(record=False)
    denied(lambda: w.api().view("nurse-token-1", w.task.task_id), "wrong_state")
# ------------------------------------------------------------------ no model can reach this
@pytest.mark.parametrize("name", ["tools.py", "loop.py", "verifier.py", "provenance.py", "packet.py", "runtime_app.py", "index.py"])
def test_nothing_the_model_can_reach_knows_about_the_review_api(name):
    code = (SRC / name).read_text(encoding="utf-8")
    for forbidden in ("review_api", "ReviewApi", "reviews", "ReviewStore", "roles"):
        assert f"import {forbidden}" not in code and f"from .{forbidden}" not in code and f"from . import {forbidden}" not in code, (name, forbidden)
