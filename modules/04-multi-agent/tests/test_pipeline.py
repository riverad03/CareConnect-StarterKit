"""End-to-end scenarios from validation to an answer (spec 04-evidence-investigation, tasks 4.1 to 4.5).
Covers T05, T06, T08, T09, T10, T12 and T13 on the real stack (tests/stack.py): everything is real code except the
models, the specialist's model and Genesys Cloud, which are scripted. Each test checks the outcome AND what must not
have happened. Fictional text. Self-contained (E2).
"""
from __future__ import annotations
import json
import pytest
from fakes import FakeBedrock, governed, FakeAuditLog
from investigation.engine import Retryable
from investigation.pipeline import OWNER, SpecialistUnavailable, CurrentFacts
from investigation.review_api import ReviewDenied
from investigation.reviews import StaleReview
from investigation.tools import alias_for
from stack import (A, B, NURSE, NURSE_TOKEN, OTHER_NURSE, OTHER_TOKEN, AGENT_TOKEN, SENTENCE, Stack, ehr_fact, script_confirmed, script_correction,
                   script_negative, script_nothing, script_unread, script_wrong_subject, verifier_says)
def states(s, task_id):
    return [e["to_state"] for e in s.tasks.events(task_id)]
def final(s, task_id):
    return s.pipeline.result_for(task_id)
# ------------------------------------------------------------------ T05: a referral leads to the note, a person accepts, the rules say not required
def test_T05_from_a_question_to_an_answer_only_through_a_person():
    s = Stack()
    task = s.ask(script_confirmed).task
    assert s.task(task.task_id).state == "REVIEW_PENDING"
    assert states(s, task.task_id) == ["RECEIVED", "CHECKED", "QUEUED", "INVESTIGATING", "VALIDATING", "VERIFYING", "REVIEW_PENDING"]
    assert s.counters["specialist_calls"] == 0 and final(s, task.task_id) is None            # nothing decided, nothing sent to the rules, yet
    view = s.api.view(NURSE_TOKEN, task.task_id)
    assert view["candidate"] == "supports_true" and view["verifier"]["status"] == "supported" and view["evidence"][0]["quote"] == SENTENCE
    assert s.accept(task.task_id)["status"] == "recorded"
    done = s.task(task.task_id)
    assert done.state == "DECIDED" and states(s, task.task_id)[-3:] == ["REVIEW_PENDING", "RECHECKING", "DECIDED"]
    result = final(s, task.task_id)
    assert (result["determination"], result["reason_code"]) == ("not_required", "documented")
    assert (result["accepted_value"], result["accepted_by"], result["review_version"], result["policy_version"]) == ("true", NURSE, 2, "v1.abc")
    assert len(result["evidence"]) == 1 and result["evidence"][0].endswith(":1:p2")           # the source and the reviewer are on the record
def test_the_specialist_gets_exactly_the_unchanged_version_1_request():
    s = Stack()
    task = s.ask(script_confirmed).task
    s.accept(task.task_id)
    (request,) = s.specialist_requests
    assert request == {"procedure_id": "scan", "plan_id": "plan_b", "facts": [{"id": "fact_one", "present": True}]}
    assert set(request) == {"procedure_id", "plan_id", "facts"}                               # no task, no subject, no document, no reviewer
def test_nothing_reaches_the_specialist_before_a_person_accepts():
    s = Stack()
    task = s.ask(script_confirmed).task
    s.api.decide(NURSE_TOKEN, task.task_id, {"action": "defer", "expected_version": 1})
    assert s.counters["specialist_calls"] == 0
# ------------------------------------------------------------------ T13: a human verifies an explicit negative
def test_T13_a_verified_negative_on_silver_gives_required_with_source_and_reviewer():
    s = Stack()
    task = s.ask(script_negative).task
    s.accept(task.task_id, value="false", rationale="The corrected note says it was not shown.")
    result = final(s, task.task_id)
    assert (s.task(task.task_id).state, result["determination"], result["reason_code"], result["accepted_value"]) == ("DECIDED", "required", "review", "false")
    assert result["accepted_by"] == NURSE and result["evidence"] and s.specialist_requests[0]["facts"] == [{"id": "fact_one", "present": False}]
# ------------------------------------------------------------------ T06: a later correction conflicts with the note
def test_T06_both_passages_are_visible_and_it_stays_pending_until_a_person_resolves_it():
    s = Stack(verifier_reply=verifier_says("contradicted"))
    task = s.ask(script_correction).task
    view = s.api.view(NURSE_TOKEN, task.task_id)
    assert view["candidate"] == "conflicting" and [(e["side"], e["version"]) for e in view["evidence"]] == [("support", 1), ("contradiction", 2)]
    assert "Which note is current?" in view["gaps"]
    assert s.task(task.task_id).state == "REVIEW_PENDING" and final(s, task.task_id) is None and s.counters["specialist_calls"] == 0
# ------------------------------------------------------------------ T07-style: nothing found
def test_nothing_found_goes_to_a_person_with_no_evidence_and_is_never_a_negative():
    s = Stack()
    task = s.ask(script_nothing).task
    assert s.task(task.task_id).state == "REVIEW_PENDING" and s.tasks.events(task.task_id)[-1]["reason_code"] == "unknown_result"
    review = s.reviews.get(task.task_id)
    assert (review.candidate, review.assigned_to, review.status, review.verifier_status) == ("unknown", NURSE, "pending", "unavailable")
    assert final(s, task.task_id) is None and s.counters["specialist_calls"] == 0 and len(s.verifier_fake.requests) == 0
    view = s.api.view(NURSE_TOKEN, task.task_id)
    assert view["candidate"] == "unknown" and view["evidence"] == [] and view["notice"] == "no document evidence found"
    assert view["gaps"] == ["No document mentions the criterion."]
    assert view["searched"] == [{"tool": "search_patient_documents", "calls": 1}]       # names and counts, never the query
    assert "shoulder" not in json.dumps(view)
@pytest.mark.parametrize("reason", ["cap_tools", "cap_turns", "cap_time", "cap_tokens", "no_progress", "tool_denied", "unusable_output", "model_error"])
def test_a_stopped_search_gives_a_review_whose_gaps_are_the_fixed_words(reason):
    from investigation.packet import STOP_GAPS, stop_packet
    s = Stack()
    task = s.ask(script=None, advance=False).task
    s.engine.run_step(task.task_id, "pipeline", s.pipeline.start, s.now)
    s.packets.put(task.task_id, stop_packet("fact_one", reason))
    s.packets.put_trace(task.task_id, [{"tool": "search_patient_documents", "outcome": "ok", "results": 3}, {"tool": "search_patient_documents", "outcome": "ok", "results": 0},
                                       {"tool": "read_document_passages", "outcome": "ok"}, {"tool": "packet_check", "outcome": "rejected", "code": "x"}])
    current = s.tasks.get(task.task_id)
    s.tasks.update(task.task_id, expected_version=current.version, expected_state="INVESTIGATING", to_state="VALIDATING", reason_code="packet_stored", now=s.now)
    s.engine.run_step(task.task_id, "pipeline", s.pipeline.validate, s.now)
    assert s.task(task.task_id).state == "REVIEW_PENDING" and s.reviews.get(task.task_id).candidate == "unknown"
    view = s.api.view(NURSE_TOKEN, task.task_id)
    assert view["gaps"] == [STOP_GAPS[reason]] and view["evidence"] == []
    assert view["searched"] == [{"tool": "search_patient_documents", "calls": 2}, {"tool": "read_document_passages", "calls": 1}]
def test_an_unknown_review_expires_like_any_other():
    s = Stack()
    task = s.ask(script_nothing).task
    s.engine.expire_review(task.task_id, s.now)
    assert s.task(task.task_id).state == "EXPIRED" and final(s, task.task_id) is None
@pytest.mark.parametrize("action,end,reason", [("reject_candidate", "UNRESOLVED", "candidate_rejected"), ("defer", "UNRESOLVED", "deferred"),
                                               ("request_information", "NEEDS_INFO", "information_requested")])
def test_an_unknown_review_decided_without_a_value_ends_without_an_answer(action, end, reason):
    s = Stack()
    task = s.ask(script_nothing).task
    s.api.decide(NURSE_TOKEN, task.task_id, {"action": action, "expected_version": 1})
    assert (s.task(task.task_id).state, s.tasks.events(task.task_id)[-1]["reason_code"]) == (end, reason)
    assert final(s, task.task_id) is None and s.counters["specialist_calls"] == 0
@pytest.mark.parametrize("value", ["true", "false"])
def test_a_person_may_accept_a_value_for_an_unknown_result_and_it_is_marked_everywhere(value):
    s = Stack()
    task = s.ask(script_nothing).task
    s.accept(task.task_id, value=value, rationale="I confirmed it by phone with the clinic.")
    result = final(s, task.task_id)
    assert s.task(task.task_id).state == "DECIDED" and result["accepted_value"] == value and result["evidence"] == []
    assert result["accepted_without_document_evidence"] is True and result["accepted_by"] == NURSE
    assert s.specialist_requests[0]["facts"] == [{"id": "fact_one", "present": value == "true"}]
    accepted = [e for e in s.audit.entries if e["action"] == "accept_value" and e["outcome"] == "ok"]
    assert accepted and accepted[0]["accepted_without_document_evidence"] is True
    assert s.packets.get_record("review", task.task_id)["decisions"][-1]["accepted_without_document_evidence"] is True
def test_an_accepted_value_with_document_evidence_is_not_marked():
    s = Stack()
    task = s.ask(script_confirmed).task
    s.accept(task.task_id)
    assert "accepted_without_document_evidence" not in final(s, task.task_id)
    assert all("accepted_without_document_evidence" not in e for e in s.audit.entries)
# ------------------------------------------------------------------ T08: invalid citations, wrong subject, unauthorized reviewer
def test_T08_a_model_that_cites_another_patients_document_is_stopped_before_anything_is_reviewed():
    """It can't read that document, so the rule 'cite only what you read' stops the packet. Nothing reaches a reviewer."""
    s = Stack()
    task = s.ask(script_wrong_subject).task
    # The packet is handed back (cite only what you read) until the model stops. What it cited is dropped: the result is unknown.
    assert s.packets.get(task.task_id)["assessment"] == "unknown" and s.packets.get(task.task_id)["support"] == []
    assert s.task(task.task_id).state == "REVIEW_PENDING" and s.reviews.get(task.task_id).candidate == "unknown"
    assert s.api.view(NURSE_TOKEN, task.task_id)["evidence"] == []
    assert s.counters["specialist_calls"] == 0
def test_T08_a_forged_packet_citing_another_patients_document_is_quarantined_by_provenance():
    """Defense in depth: even if a packet were written straight into storage, provenance catches the scope failure and seals it."""
    s = Stack()
    task = s.ask(script=None, advance=False).task
    s.engine.run_step(task.task_id, "pipeline", s.pipeline.start, s.now)
    forged = {"criterion_id": "fact_one", "assessment": "supports_true", "contradictions": [], "gaps": [], "stop_reason": "packet_submitted",
              "support": [{"doc": alias_for(task.task_id, "b_note"), "version": 1, "passage": "p1", "start": 0, "end": 10, "interpretation": "Forged."}]}
    s.packets.put(task.task_id, forged)
    current = s.tasks.get(task.task_id)
    s.tasks.update(task.task_id, expected_version=current.version, expected_state="INVESTIGATING", to_state="VALIDATING", reason_code="packet_stored", now=s.now)
    s.engine.run_step(task.task_id, "pipeline", s.pipeline.validate, s.now)
    assert s.task(task.task_id).state == "UNRESOLVED" and s.tasks.events(task.task_id)[-1]["reason_code"] == "quarantined"
    assert s.packets.get(task.task_id) is None and s.packets.get_quarantined(task.task_id) == forged           # sealed, kept for an operator
    assert s.reviews.get(task.task_id) is None
    with pytest.raises(ReviewDenied):
        s.api.view(NURSE_TOKEN, task.task_id)
    assert s.counters["specialist_calls"] == 0
def test_T08_a_citation_to_a_passage_it_never_read_does_not_become_evidence():
    s = Stack()
    task = s.ask(script_unread).task
    assert s.reviews.get(task.task_id).candidate == "unknown" and s.packets.get_record("evidence", task.task_id)["evidence"] == []
def test_T08_an_unauthorized_or_unassigned_reviewer_gets_nothing_and_changes_nothing():
    s = Stack()
    task = s.ask(script_confirmed).task
    for token, code in ((None, "unauthenticated"), (AGENT_TOKEN, "forbidden"), (OTHER_TOKEN, "not_found")):
        for call in (lambda: s.api.view(token, task.task_id), lambda: s.accept(task.task_id, token=token, version=1)):
            with pytest.raises(ReviewDenied) as error:
                call()
            assert error.value.code == code
    assert s.task(task.task_id).state == "REVIEW_PENDING" and s.reviews.get(task.task_id).status == "pending" and s.counters["specialist_calls"] == 0
# ------------------------------------------------------------------ T09: the verifier can't pass anything
def test_T09_a_disabled_verifier_is_shown_as_unavailable_and_the_review_still_waits_for_a_person():
    s = Stack(verifier_enabled=False)
    task = s.ask(script_confirmed).task
    assert s.verifier_fake.requests == []
    view = s.api.view(NURSE_TOKEN, task.task_id)
    assert view["verifier"] == {"status": "unavailable", "reason": "disabled", "findings": []}
    assert s.task(task.task_id).state == "REVIEW_PENDING" and s.counters["specialist_calls"] == 0
def test_T09_a_favorable_verifier_does_not_decide_anything():
    s = Stack(verifier_reply=verifier_says("supported"))
    task = s.ask(script_confirmed).task
    assert s.reviews.get(task.task_id).verifier_status == "supported"
    assert s.task(task.task_id).state == "REVIEW_PENDING" and final(s, task.task_id) is None
def test_T09_a_verifier_that_gives_nonsense_is_unavailable():
    s = Stack(verifier_reply=lambda request: {"output": {"message": {"role": "assistant", "content": [{"text": "Looks fine to me."}]}}, "stopReason": "end_turn",
                                              "usage": {"inputTokens": 1, "outputTokens": 1}})
    task = s.ask(script_confirmed).task
    assert s.api.view(NURSE_TOKEN, task.task_id)["verifier"]["status"] == "unavailable"
# ------------------------------------------------------------------ T12: rejecting, deferring and asking for documents
@pytest.mark.parametrize("action,end,reason", [("reject_candidate", "UNRESOLVED", "candidate_rejected"), ("defer", "UNRESOLVED", "deferred"),
                                               ("request_information", "NEEDS_INFO", "information_requested")])
def test_T12_no_inferred_false_no_answer_and_no_specialist_call(action, end, reason):
    s = Stack()
    task = s.ask(script_confirmed).task
    s.api.decide(NURSE_TOKEN, task.task_id, {"action": action, "expected_version": 1})
    assert (s.task(task.task_id).state, s.tasks.events(task.task_id)[-1]["reason_code"]) == (end, reason)
    assert final(s, task.task_id) is None and s.counters["specialist_calls"] == 0 and s.reviews.get(task.task_id).decision_value is None
def test_T12_a_rejected_or_deferred_question_can_be_asked_again_and_gets_a_new_task():
    s = Stack()
    first = s.ask(script_confirmed).task
    s.api.decide(NURSE_TOKEN, first.task_id, {"action": "reject_candidate", "expected_version": 1})
    again = s.ask(script_confirmed)
    assert again.created and again.task.task_id != first.task_id
# ------------------------------------------------------------------ T10: duplicates, repeated approval, changed rules
def test_T10_duplicate_deliveries_of_every_step_change_nothing():
    s = Stack()
    task = s.ask(script_confirmed).task
    packet_before, review_before, events_before = s.packets.get(task.task_id), s.reviews.get(task.task_id), s.tasks.events(task.task_id)
    runs = s.investigator.requests[:]
    for handler in (s.pipeline.start, s.pipeline.investigate, s.pipeline.validate, s.pipeline.verify):
        for _ in range(2):
            assert s.engine.run_step(task.task_id, "worker_b", handler, s.now).status in ("noop", "done")
    assert s.packets.get(task.task_id) == packet_before and s.reviews.get(task.task_id) == review_before
    assert s.tasks.events(task.task_id) == events_before and s.investigator.requests == runs and len(s.verifier_fake.requests) == 1
def test_T10_a_repeated_approval_is_one_decision_and_one_answer():
    s = Stack()
    task = s.ask(script_confirmed).task
    s.accept(task.task_id)
    for version in (1, 2, 3):
        with pytest.raises(ReviewDenied) as error:
            s.accept(task.task_id, version=version, value="false")
        assert error.value.code in ("stale_review", "wrong_state")
    assert final(s, task.task_id)["accepted_value"] == "true" and s.counters["specialist_calls"] == 1
    assert len(s.packets.get_record("review", task.task_id)["decisions"]) == 1
def test_T10_a_step_run_twice_after_the_answer_is_still_one_answer():
    s = Stack()
    task = s.ask(script_confirmed).task
    s.accept(task.task_id)
    for handler in (s.pipeline.apply_decision, s.pipeline.recheck):
        assert s.engine.run_step(task.task_id, "worker_b", handler, s.now).status == "noop"
    assert s.counters["specialist_calls"] == 1 and s.task(task.task_id).state == "DECIDED"
def test_T10_changed_rules_while_waiting_invalidate_the_review_and_nothing_is_decided():
    s = Stack()
    task = s.ask(script_confirmed).task
    s.pipeline.policy_version = "v2.new"                                    # the scenario was republished while the review waited
    s.accept(task.task_id)
    assert s.task(task.task_id).state == "UNRESOLVED" and s.tasks.events(task.task_id)[-1]["reason_code"] == "policy_changed"
    assert s.reviews.get(task.task_id).status == "invalidated" and final(s, task.task_id) is None and s.counters["specialist_calls"] == 0
# ------------------------------------------------------------------ the recheck: each thing that can change while a review waits
def accept_then_change(change, script=script_confirmed):
    s = Stack()
    task = s.ask(script).task
    s.api.after_decision = lambda task_id: None                              # record the decision, but hold off the recheck
    s.accept(task.task_id)
    change(s, task)
    s.pipeline.apply_decision and s.engine.run_step(task.task_id, OWNER, s.pipeline.apply_decision, s.now)
    s.engine.run_step(task.task_id, OWNER, s.pipeline.recheck, s.now)
    return s, task
def reasons(s, task):
    return [e["reason_code"] for e in s.tasks.events(task.task_id)][-2:]
def test_the_plan_changed():
    s, task = accept_then_change(lambda s, t: setattr(s.facts, "value", CurrentFacts(A, "plan_a", [ehr_fact("unknown")])))
    assert s.task(task.task_id).state == "UNRESOLVED" and reasons(s, task)[-1] == "plan_changed" and s.counters["specialist_calls"] == 0
def test_the_structured_record_now_settles_it():
    s, task = accept_then_change(lambda s, t: setattr(s.facts, "value", CurrentFacts(A, "plan_b", [ehr_fact("false")])))
    assert s.task(task.task_id).state == "UNRESOLVED" and reasons(s, task)[-1] == "facts_changed" and s.counters["specialist_calls"] == 0
def test_the_record_belongs_to_someone_else():
    s, task = accept_then_change(lambda s, t: setattr(s.facts, "value", CurrentFacts(B, "plan_b", [ehr_fact("unknown")])))
    assert s.task(task.task_id).state == "UNRESOLVED" and reasons(s, task)[-1] == "subject_mismatch"
def test_the_record_cannot_be_read():
    s, task = accept_then_change(lambda s, t: setattr(s.facts, "value", None))
    assert s.task(task.task_id).state == "UNRESOLVED" and reasons(s, task)[-1] == "facts_unavailable"
def test_a_garbled_record_fails_closed():
    s, task = accept_then_change(lambda s, t: setattr(s.facts, "value", CurrentFacts(A, "plan_b", [{"id": "fact_one", "present": False}])))
    assert s.task(task.task_id).state == "UNRESOLVED" and reasons(s, task)[-1] == "facts_invalid"
def test_the_document_changed_under_the_review():
    def tamper(s, t):
        text, stored = s.documents._docs[(A, "spec_note", 1)]
        s.documents._docs[(A, "spec_note", 1)] = (text.replace("confirms", "denies "), stored)
    s, task = accept_then_change(tamper)
    assert s.task(task.task_id).state == "UNRESOLVED" and reasons(s, task)[-1] == "evidence_changed" and s.counters["specialist_calls"] == 0
def test_the_reviewer_lost_the_role_before_the_recheck_so_a_new_review_is_made():
    s, task = accept_then_change(lambda s, t: s.roles.current.__setitem__(NURSE, frozenset()))
    assert s.task(task.task_id).state == "REVIEW_PENDING" and reasons(s, task)[-1] == "review_invalidated"
    fresh = s.reviews.get(task.task_id)
    assert (fresh.status, fresh.version, fresh.decision_value) == ("pending", 4, None)           # a new review; the old decision is gone
    assert s.counters["specialist_calls"] == 0 and final(s, task.task_id) is None
    s.roles.current[NURSE] = frozenset({"CareConnect PA Reviewer (demo)"})                      # restored: the same person can decide again
    assert s.accept(task.task_id)["review_version"] == 5
    s.pipeline.resume(task.task_id)                                                             # (this helper held the API's own follow-up back)
    assert s.task(task.task_id).state == "DECIDED" and s.counters["specialist_calls"] == 1
def test_the_old_decision_cannot_be_replayed_against_the_new_review():
    s, task = accept_then_change(lambda s, t: s.roles.current.__setitem__(NURSE, frozenset()))
    s.roles.current[NURSE] = frozenset({"CareConnect PA Reviewer (demo)"})
    for old in (1, 2, 3):
        with pytest.raises(ReviewDenied) as error:
            s.accept(task.task_id, version=old)
        assert error.value.code == "stale_review"
    assert s.counters["specialist_calls"] == 0
def test_a_decision_with_no_rationale_on_file_is_not_trusted():
    s, task = accept_then_change(lambda s, t: s.packets._records.pop(("review", t.task_id)))
    assert s.task(task.task_id).state == "REVIEW_PENDING" and reasons(s, task)[-1] == "review_invalidated" and s.counters["specialist_calls"] == 0
# ------------------------------------------------------------------ the specialist
def test_a_specialist_that_cant_be_reached_is_retried_then_succeeds():
    calls = {"n": 0}
    def flaky(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise SpecialistUnavailable()
        from stack import core, specialist_runtime
        return core.handle(request, rt_factory=lambda: specialist_runtime())
    s = Stack(specialist=flaky)
    task = s.ask(script_confirmed).task
    s.api.after_decision = lambda task_id: None
    s.accept(task.task_id)
    s.engine.run_step(task.task_id, OWNER, s.pipeline.apply_decision, s.now)
    first = s.engine.run_step(task.task_id, OWNER, s.pipeline.recheck, s.now, attempt=1)
    assert first.status == "retry" and s.task(task.task_id).state == "RECHECKING" and final(s, task.task_id) is None
    second = s.engine.run_step(task.task_id, OWNER, s.pipeline.recheck, s.now, attempt=2)
    assert second.status == "done" and s.task(task.task_id).state == "DECIDED"
def test_a_specialist_that_stays_down_fails_the_task_safely_with_a_dead_letter():
    s = Stack(specialist=lambda request: (_ for _ in ()).throw(SpecialistUnavailable()))
    task = s.ask(script_confirmed).task
    s.api.after_decision = lambda task_id: None
    s.accept(task.task_id)
    s.engine.run_step(task.task_id, OWNER, s.pipeline.apply_decision, s.now)
    outcome = s.engine.run_step(task.task_id, OWNER, s.pipeline.recheck, s.now, attempt=3)
    assert outcome.status == "dead" and s.task(task.task_id).state == "FAILED" and final(s, task.task_id) is None
    assert s.dead.records[0]["reason_code"] == "retries_exhausted" and s.dead.records[0]["error_type"] == "Retryable"
def test_a_specialist_reply_that_is_not_a_result_is_refused():
    s = Stack(specialist=lambda request: {"determination": "approved", "reason_code": "x", "explanation": "ok", "ai_generated": False})
    task = s.ask(script_confirmed).task
    s.accept(task.task_id)
    assert s.task(task.task_id).state == "UNRESOLVED" and s.tasks.events(task.task_id)[-1]["reason_code"] == "specialist_refused" and final(s, task.task_id) is None
# ------------------------------------------------------------------ conflicting structured facts go straight to a person
def test_conflicting_structured_facts_get_a_review_with_nothing_to_search_and_still_need_a_person():
    s = Stack()
    result = s.ask(script=None, status="conflicting")
    task = result.task
    assert s.task(task.task_id).state == "REVIEW_PENDING" and s.investigator.requests == [] and s.packets.get(task.task_id) is None
    view = s.api.view(NURSE_TOKEN, task.task_id)
    assert view["candidate"] == "facts_conflict" and view["evidence"] == [] and view["verifier"]["reason"] == "nothing_to_verify"
    s.facts.value = CurrentFacts(A, "plan_b", [ehr_fact("conflicting")])                         # still in conflict when rechecked
    s.accept(task.task_id, value="false", rationale="Reconciled in the source systems.")
    assert s.task(task.task_id).state == "DECIDED" and final(s, task.task_id)["accepted_value"] == "false"
# ------------------------------------------------------------------ privacy of everything stored outside protected storage
def test_nothing_outside_protected_storage_holds_text_after_a_whole_story(capsys):
    s = Stack()
    task = s.ask(script_confirmed).task
    s.accept(task.task_id, rationale="A private rationale about this patient.")
    visible = json.dumps([s.tasks.events(task.task_id), s.dead.records, s.audit.entries, s.packets.get_trace(task.task_id)], default=str) + capsys.readouterr().out
    for private in (SENTENCE, "A private rationale", "osteoarthritis", "Imaging", "spec_note", A):
        assert private not in visible, private
def test_replay_shows_checks_reviewer_and_result_and_no_text():
    from investigation.replay import replay, render
    s = Stack()
    task = s.ask(script_confirmed).task
    before = replay(s.tasks, s.packets, task.task_id, reviews=s.reviews)
    assert before["reviewer"]["status"] != "decided" and before["result"] is None
    assert {c["check"] for c in before["checks"]} == {"provenance", "verifier"}
    s.accept(task.task_id, rationale="A private rationale about this patient.")
    story = replay(s.tasks, s.packets, task.task_id, reviews=s.reviews)
    assert story["final"] and story["reviewer"]["by"] == NURSE and story["reviewer"]["action"]
    assert story["result"]["determination"] == "not_required" and story["result"]["accepted_by"] == NURSE
    assert all(t["tool"] not in ("provenance", "verifier") for t in story["tool_calls"])
    visible = json.dumps(story, default=str) + render(story)
    for private in (SENTENCE, "A private rationale", "osteoarthritis", "Imaging", A):
        assert private not in visible, private
    assert replay(s.tasks, s.packets, "missing", reviews=s.reviews) is None

# ------------------------------------------------------------------ one hostile passage no longer stops the investigation (p5, sandbox)
def test_a_blocked_passage_is_withheld_the_investigation_goes_on_and_the_reviewer_is_told():
    from fakes import BLOCK as _BLOCK
    s = Stack()
    task = s.ask(script_confirmed, advance=False).task
    from fakes import FakeBedrock, FakeAuditLog, governed
    fake = FakeBedrock(script_confirmed(task.task_id), guard=lambda text: _BLOCK if "does not show" in text else {"action": "NONE", "outputs": [], "assessments": []})
    s.runtime_deps.model = governed(fake, FakeAuditLog())
    s.pipeline.advance(task.task_id)
    assert s.task(task.task_id).state == "REVIEW_PENDING"                      # not stopped by one blocked passage
    trace = s.packets.get_trace(task.task_id)
    withheld = sorted({r for e in trace for r in e.get("withheld") or []})
    assert withheld and all(r.endswith(":p2") for r in withheld)
    view = s.api.view(NURSE_TOKEN, task.task_id)
    assert view["withheld"] == withheld and "does not show" not in json.dumps(view)

# ------------------------------------------------------------------ the recheck of an unknown result (no evidence)
def test_the_recheck_of_an_unknown_acceptance_passes_on_the_empty_evidence_set():
    s, task = accept_then_change(lambda s, t: None, script_nothing)
    assert s.task(task.task_id).state == "DECIDED" and final(s, task.task_id)["accepted_without_document_evidence"] is True
def test_the_recheck_of_an_unknown_acceptance_still_checks_the_reviewer_role():
    s, task = accept_then_change(lambda s, t: s.roles.current.__setitem__(NURSE, frozenset()), script_nothing)
    assert s.task(task.task_id).state == "REVIEW_PENDING" and reasons(s, task)[-1] == "review_invalidated"
    assert s.reviews.get(task.task_id).candidate == "unknown" and s.counters["specialist_calls"] == 0
def test_the_recheck_of_an_unknown_acceptance_still_checks_the_plan_and_the_record():
    s, task = accept_then_change(lambda s, t: setattr(s.facts, "value", CurrentFacts(A, "plan_a", [ehr_fact("unknown")])), script_nothing)
    assert s.task(task.task_id).state == "UNRESOLVED" and reasons(s, task)[-1] == "plan_changed"
    s, task = accept_then_change(lambda s, t: setattr(s.facts, "value", CurrentFacts(A, "plan_b", [ehr_fact("true")])), script_nothing)
    assert s.task(task.task_id).state == "UNRESOLVED" and reasons(s, task)[-1] == "facts_changed"
def test_the_recheck_of_an_unknown_acceptance_fails_if_the_packet_now_cites_evidence():
    def swap(s, t):
        s.packets.put(t.task_id, {"criterion_id": "fact_one", "assessment": "supports_true", "contradictions": [], "gaps": [], "stop_reason": "packet_submitted",
                                  "support": [{"doc": alias_for(t.task_id, "spec_note"), "version": 1, "passage": "p2", "start": 0, "end": 5, "interpretation": "x"}]})
    s, task = accept_then_change(swap, script_nothing)
    assert s.task(task.task_id).state == "UNRESOLVED" and reasons(s, task)[-1] == "evidence_changed"
