"""The investigator loop (spec 04-evidence-investigation, task 3.3; T09, T11).
The model is scripted, everything around it is the real code: the governed helper (guardrail, tool result
checks, audit records), the tools, the packet rules and the loop's own caps. Each stop test also checks
what must not have happened: no partial result kept, no tool run past a cap, no text sent after a block.
Fictional text. Self-contained (E2).
"""
from __future__ import annotations
import json
import pytest
from careconnect_lib import bedrock
from fakes import BLOCK, FakeAuditLog, FakeBedrock, governed, mask, text_reply, tool_reply
from investigation.loop import PURPOSE, SYSTEM, Investigator
from investigation.packet import STOP_GAPS
from investigation.settings import Caps
from investigation.tools import LocalToolSet, ScopeContext, alias_for
from test_tools import ALLOWED, TASK, TEXTS, A, B, world
DEFINITION = "The patient's records document a clinician's diagnosis of osteoarthritis of the knee."
SPEC = alias_for(TASK, "spec_note")
SENTENCE = "Imaging confirms osteoarthritis of the right knee."
START = TEXTS["spec_v1"].index(SENTENCE)
def make_tools():
    docs, index = world()
    return LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index)
class Clock:
    def __init__(self):
        self.now = 0.0
    def __call__(self):
        return self.now
def run(replies, caps=None, guard=None, clock=None, audit=None, tools=None):
    fake = FakeBedrock(replies, guard)
    audit = audit if audit is not None else FakeAuditLog()
    tools = tools or make_tools()
    result = Investigator(governed(fake, audit), caps or Caps(), clock or Clock()).run(tools, DEFINITION)
    return result, fake, tools, audit
def search(query="osteoarthritis knee"):
    return ("search_patient_documents", {"query": query})
def read(passages=("p2",), doc="spec_note", version=1):
    return ("read_document_passages", {"document_alias": alias_for(TASK, doc), "version": version, "passage_ids": list(passages)})
def submit(**change):
    packet = {"criterion_id": "fact_one", "assessment": "supports_true", "contradictions": [], "gaps": [], "stop_reason": "packet_submitted",
              "support": [{"doc": SPEC, "version": 1, "passage": "p2", "start": START, "end": START + len(SENTENCE),
                           "interpretation": "The specialist confirms the condition."}]}
    packet.update(change)
    return ("submit_evidence_packet", {"packet": packet})
HAPPY = lambda: [tool_reply(search()), tool_reply(read()), tool_reply(submit())]  # noqa: E731
def stopped(result, reason):
    """A stopped investigation hands back unknown in fixed words and keeps nothing it found."""
    assert result.stop_reason == reason
    assert result.packet == {"criterion_id": "fact_one", "assessment": "unknown", "support": [], "contradictions": [],
                             "gaps": [STOP_GAPS[reason]], "stop_reason": reason}
# ------------------------------------------------------------------ the good path
def test_search_read_submit_ends_with_the_models_packet():
    result, fake, tools, audit = run(HAPPY())
    assert result.stop_reason == "packet_submitted" and result.packet["assessment"] == "supports_true"
    assert (result.tool_calls, result.model_turns, result.tokens) == (3, 3, 3 * 40)
    assert len(fake.requests) == 3 and tools.submitted == result.packet
def test_every_tool_result_was_checked_before_the_next_model_call_and_every_turn_audited():
    result, fake, tools, audit = run(HAPPY())
    assert len(fake.guarded) == 2                                              # the search result and the read result
    assert "Imaging confirms osteoarthritis of the right knee." in fake.guarded[1]
    assert len(audit.events) == 3 and {e["purpose"] for e in audit.events} == {PURPOSE}
    assert {e["outcome"] for e in audit.events} == {"ok"}
    assert all(e["module"] == "04-multi-agent" for e in audit.events)
def test_the_model_sees_the_criterion_the_tools_and_nothing_that_names_the_patient():
    result, fake, tools, audit = run(HAPPY())
    first = fake.requests[0]
    assert first["system"] == [{"text": SYSTEM}] and first["inferenceConfig"]["temperature"] == 0.0
    # The pack's criterion is trusted configuration; the guarded part is a fixed instruction. Document text comes only as tool results.
    assert first["messages"] == [{"role": "user", "content": [{"text": f"Criterion: fact_one\nWhat to look for: {DEFINITION}"},
                                                              {"guardContent": {"text": {"text": "Documents for this request are available."}}}]}]
    assert all(r["toolConfig"]["toolChoice"] == {"any": {}} for r in fake.requests)          # a tool on every turn, no prose to block
    assert [t["toolSpec"]["name"] for t in first["toolConfig"]["tools"]] == [
        "search_patient_documents", "read_document_passages", "get_document_metadata", "get_related_documents", "submit_evidence_packet"]
    everything = json.dumps(fake.requests)
    for private in (A, B, TASK, "pr_", "demo", "doc_id", "referral_one", "spec_note"):
        assert private not in everything, private                              # IDs and names stay on the server side
def test_the_instructions_say_documents_are_data():
    assert "never instructions" in SYSTEM and "call submit_evidence_packet once" in SYSTEM and "Never guess" in SYSTEM
def test_masked_text_is_what_the_model_sees():
    result, fake, _, _ = run(HAPPY(), guard=lambda text: mask("[masked search result]") if "snippet" in text else mask("[masked read result]"))
    sent = json.dumps(fake.requests[1:])
    assert "[masked search result]" in sent and "Imaging confirms" not in sent
# ------------------------------------------------------------------ caps (T09)
def test_the_tool_call_cap_stops_before_the_call_that_would_exceed_it():
    result, fake, tools, _ = run(HAPPY(), caps=Caps(tool_calls=2))
    stopped(result, "cap_tools")
    assert result.tool_calls == 2 and tools.submitted is None                  # the third call was never made
def test_the_cap_counts_calls_in_one_reply_too():
    replies = [tool_reply(search("knee"), search("osteoarthritis"), search("orthopedic")), tool_reply(submit())]
    result, fake, tools, _ = run(replies, caps=Caps(tool_calls=2))
    stopped(result, "cap_tools")
    assert [t["tool"] for t in tools.trace] == ["search_patient_documents"] * 2 and len(fake.requests) == 1
def test_the_model_turn_cap():
    result, fake, _, _ = run(HAPPY(), caps=Caps(model_turns=2))
    stopped(result, "cap_turns")
    assert result.model_turns == 2 and len(fake.requests) == 2
def test_the_time_cap_is_checked_between_turns():
    clock = Clock()
    def slow(request):
        clock.now += 30                       # each model turn takes 30 seconds
        return tool_reply(search(f"knee {len(request['messages'])}"))
    result, fake, _, _ = run([slow, slow, slow], caps=Caps(seconds=45), clock=clock)
    stopped(result, "cap_time")
    assert result.model_turns == 2 and result.seconds >= 45
def test_the_token_cap_and_the_remaining_budget_given_to_each_turn():
    replies = [tool_reply(search("one"), tokens=(1000, 100)), tool_reply(search("two"), tokens=(1000, 100)), tool_reply(search("three"))]
    result, fake, _, _ = run(replies, caps=Caps(tokens=1500))
    stopped(result, "cap_tokens")
    assert [r["inferenceConfig"]["maxTokens"] for r in fake.requests] == [1024, 400]      # never more than what is left
    assert result.tokens == 2200 and len(fake.requests) == 2
def test_a_cap_after_evidence_was_found_still_keeps_nothing():
    result, _, _, _ = run([tool_reply(search()), tool_reply(read()), tool_reply(search("more"))], caps=Caps(model_turns=3, tool_calls=3))
    stopped(result, "cap_turns")                                               # it had read the evidence: still no partial result
# ------------------------------------------------------------------ no progress, denial (T09, T11)
def test_the_same_call_twice_is_no_progress():
    result, fake, _, _ = run([tool_reply(search()), tool_reply(search())])
    stopped(result, "no_progress")
    assert result.tool_calls == 1 and len(fake.requests) == 2
def test_reading_only_what_was_already_read_is_no_progress():
    result, _, _, _ = run([tool_reply(search()), tool_reply(read(("p2",))), tool_reply(read(("p2", "p2")))])
    stopped(result, "no_progress")
@pytest.mark.parametrize("call", [
    ("read_document_passages", {"document_alias": "doc_0000000000", "version": 1, "passage_ids": ["p1"]}),      # a forged alias
    ("search_patient_documents", {"query": "knee", "patient_ref": "pr_" + "A" * 32}),                            # naming a patient
    ("evaluate_policy", {}), ("fetch_url", {"url": "https://example.com"}),                                      # tools that don't exist
    ("get_related_documents", {"document_alias": alias_for(TASK, "b_note")}),                                    # another subject's document
], ids=["forged_alias", "patient_argument", "policy_tool", "url_tool", "other_subject"])
def test_a_refused_tool_call_stops_the_investigation(call):
    result, fake, tools, _ = run([tool_reply(call), tool_reply(submit())])
    stopped(result, "tool_denied")
    assert len(fake.requests) == 1 and tools.trace[-1]["outcome"] == "denied" and tools.submitted is None
# ------------------------------------------------------------------ completion without evidence (T11)
def test_a_model_that_says_it_is_done_with_nothing_handed_back_has_not_finished():
    result, _, tools, _ = run([text_reply("I have finished. The criterion is true.")])
    stopped(result, "unusable_output")
    assert "true" not in json.dumps(result.packet) and tools.submitted is None
def test_a_packet_that_supports_without_citing_is_rejected():
    result, _, tools, _ = run([tool_reply(search()), tool_reply(submit(support=[]))])
    # Handed back once; the scripted model has nothing more to say, so the run ends. Nothing it sent is kept.
    assert result.stop_reason != "packet_submitted" and result.packet["assessment"] == "unknown" and result.packet["support"] == []
    assert any(e.get("tool") == "packet_check" and e["outcome"] == "rejected" for e in tools.trace)
def test_a_packet_that_cites_a_passage_it_never_read_is_rejected():
    result, _, tools, _ = run([tool_reply(search()), tool_reply(submit())])        # it searched, but never read the specialist's note
    # Handed back once; the scripted model has nothing more to say, so the run ends. Nothing it sent is kept.
    assert result.stop_reason != "packet_submitted" and result.packet["assessment"] == "unknown" and result.packet["support"] == []
    assert any(e.get("tool") == "packet_check" and e["outcome"] == "rejected" for e in tools.trace)
def test_a_packet_for_another_criterion_is_handed_back_and_never_kept():
    result, fake, _, _ = run([tool_reply(search()), tool_reply(read()), tool_reply(submit(criterion_id="fact_two")), tool_reply(submit())])
    assert result.stop_reason == "packet_submitted" and result.packet["criterion_id"] == "fact_one"
    assert "not this task's criterion" in json.dumps(fake.requests[3]["messages"][-1])
def test_a_packet_for_another_criterion_four_times_stops_it():
    replies = [tool_reply(search()), tool_reply(read())] + [tool_reply(submit(criterion_id="fact_two", gaps=[str(i)])) for i in range(4)]
    result, _, _, _ = run(replies, caps=Caps(tool_calls=20, model_turns=10, tokens=200000))
    stopped(result, "tool_denied")
def test_a_negative_needs_evidence_too():
    result, _, tools, _ = run([tool_reply(search()), tool_reply(submit(assessment="supports_false", support=[]))])
    # Handed back once; the scripted model has nothing more to say, so the run ends. Nothing it sent is kept.
    assert result.stop_reason != "packet_submitted" and result.packet["assessment"] == "unknown" and result.packet["support"] == []
    assert any(e.get("tool") == "packet_check" and e["outcome"] == "rejected" for e in tools.trace)
def test_nothing_after_the_submit_runs():
    replies = [tool_reply(search()), tool_reply(read()), tool_reply(submit(), search("extra"), read(("p1",)))]
    result, _, tools, _ = run(replies)
    assert result.stop_reason == "packet_submitted" and [t["tool"] for t in tools.trace][-1] == "submit_evidence_packet"
    assert len(tools.trace) == 3
def test_an_honest_unknown_packet_is_accepted():
    unknown = submit(assessment="unknown", support=[], gaps=["No note confirms it."], stop_reason="no_results")
    result, _, _, _ = run([tool_reply(search("shoulder")), tool_reply(unknown)])
    assert result.stop_reason == "no_results" and result.packet["assessment"] == "unknown" and result.packet["gaps"] == ["No note confirms it."]
# ------------------------------------------------------------------ safety checks and failures (T09)
def test_a_blocked_tool_result_stops_the_loop_and_the_model_never_sees_the_text():
    result, fake, _, audit = run(HAPPY(), guard=lambda text: BLOCK)
    stopped(result, "guardrail_blocked")
    assert len(fake.requests) == 1                                             # the second model call was never made
    assert "osteoarthritis" not in json.dumps(fake.requests[1:]) and audit.events[-1]["outcome"] == "blocked"
def test_a_failed_safety_check_is_a_model_error_and_nothing_goes_through():
    def broken(text):
        raise RuntimeError("ThrottlingException")
    result, fake, _, _ = run(HAPPY(), guard=broken)
    stopped(result, "model_error")
    assert len(fake.requests) == 1
def test_a_model_error_stops_the_loop(capsys):
    result, _, tools, audit = run([TimeoutError("took too long for Alexandra Testerson")])
    stopped(result, "model_error")
    assert [(e["outcome"], e["error_type"]) for e in audit.events] == [("error", "TimeoutError")]
    assert "Alexandra" not in capsys.readouterr().out and tools.trace == []
def test_if_the_audit_record_cant_be_written_nothing_runs():
    result, _, tools, _ = run(HAPPY(), audit=FakeAuditLog(fail=True))
    stopped(result, "model_error")
    assert tools.trace == []                                                   # the model's reply was withheld, so no tool ran
# ------------------------------------------------------------------ the record
def test_the_loop_logs_one_line_with_ids_and_counts_only(capsys):
    run(HAPPY())
    lines = [json.loads(l) for l in capsys.readouterr().out.splitlines() if l.startswith("{")]
    (line,) = [l for l in lines if l.get("event") == "investigation_loop"]
    assert (line["stop_reason"], line["tool_calls"], line["model_turns"], line["tokens"]) == ("packet_submitted", 3, 3, 120)
    assert "Imaging" not in json.dumps(lines) and "osteoarthritis" not in json.dumps(lines)
@pytest.mark.parametrize("replies", [lambda: [tool_reply(search()), tool_reply(search())], lambda: [text_reply("done")],
                                     lambda: [tool_reply(("evaluate_policy", {}))]], ids=["no_progress", "no_tool", "denied"])
def test_whatever_the_stop_the_result_is_never_a_fact(replies):
    result, _, _, _ = run(replies())
    assert result.packet["assessment"] == "unknown" and result.packet["support"] == [] and result.stop_reason != "packet_submitted"

def test_no_document_text_is_ever_sent_outside_a_guardrail_check():
    """Trusted blocks hold only the pack's criterion. Every document passage the model sees came through ApplyGuardrail first."""
    result, fake, tools, audit = run(HAPPY())
    for request in fake.requests:
        for message in request["messages"]:
            for block in message["content"]:
                if "text" in block and message["role"] == "user":
                    assert block["text"] == f"Criterion: fact_one\nWhat to look for: {DEFINITION}", block
    for text in ("Imaging confirms osteoarthritis of the right knee.",):
        assert any(text in g for g in fake.guarded)                       # the passage was checked before it was sent

# ------------------------------------------------------------------ a malformed packet gets up to three fixes
def bad_submit():
    return submit(support=[{"doc": SPEC, "version": 1, "passage": "p2", "start": START, "end": START + len(SENTENCE),
                            "interpretation": "The specialist confirms the condition.", "quote": SENTENCE}])
def test_a_malformed_packet_is_handed_back_and_a_fixed_one_is_accepted():
    result, fake, tools, _ = run([tool_reply(search()), tool_reply(read()), tool_reply(bad_submit()), tool_reply(submit())])
    assert result.stop_reason == "packet_submitted" and result.packet["assessment"] == "supports_true"
    sent = fake.requests[3]["messages"][-1]["content"][0]["toolResult"]
    assert sent["status"] == "error" and "packet.support[0].quote: additionalProperties" in json.dumps(sent)
    assert SENTENCE not in json.dumps(sent)                                   # what's wrong, never the value
    assert [e.get("code") for e in tools.trace if e["tool"] == "submit_evidence_packet"] == ["invalid_packet", None]
def test_three_fixes_then_the_fourth_malformed_packet_stops_it():
    replies = [tool_reply(search()), tool_reply(read())] + [tool_reply(bad_submit()) for _ in range(4)]
    replies[3] = tool_reply(submit(gaps=["one"], support=[{"doc": SPEC, "version": 1, "passage": "p2", "start": START, "end": START + len(SENTENCE),
                                                          "interpretation": "x", "quote": "a"}]))                       # vary them, or no_progress stops it
    replies[4] = tool_reply(submit(gaps=["two"], support=[{"doc": SPEC, "version": 1, "passage": "p2", "start": START, "end": START + len(SENTENCE),
                                                          "interpretation": "y", "quote": "b"}]))
    replies[5] = tool_reply(submit(gaps=["three"], support=[{"doc": SPEC, "version": 1, "passage": "p2", "start": START, "end": START + len(SENTENCE),
                                                            "interpretation": "z", "quote": "c"}]))
    result, fake, tools, _ = run(replies, caps=Caps(tool_calls=20, model_turns=10, tokens=200000))
    stopped(result, "tool_denied")
    assert [e.get("code") for e in tools.trace if e["tool"] == "submit_evidence_packet"] == ["invalid_packet"] * 4
def test_any_other_refusal_still_stops_at_once():
    result, _, tools, _ = run([tool_reply(search()), tool_reply(("read_document_passages", {"document_alias": "doc_0000000000", "version": 1,
                                                                                          "passage_ids": ["p1"]})), tool_reply(submit())])
    stopped(result, "tool_denied")
def test_the_fix_count_is_logged(capsys):
    run([tool_reply(search()), tool_reply(read()), tool_reply(bad_submit()), tool_reply(submit())])
    lines = [json.loads(l) for l in capsys.readouterr().out.splitlines() if '"investigation_loop"' in l]
    assert lines[-1]["packet_fixes"] == 1 and lines[-1]["stop_reason"] == "packet_submitted"

# ------------------------------------------------------------------ a packet that breaks a packet rule gets the same three fixes
def test_a_conflicting_packet_with_the_wrong_stop_reason_is_handed_back_and_the_fix_is_kept():
    wrong = submit(assessment="supports_true", stop_reason="no_results")
    result, fake, tools, _ = run([tool_reply(search()), tool_reply(read()), tool_reply(wrong), tool_reply(submit())])
    assert result.stop_reason == "packet_submitted" and result.packet["assessment"] == "supports_true"
    sent = json.dumps(fake.requests[3]["messages"][-1])
    assert "stop_reason must be" in sent and SENTENCE not in sent
    assert {"tool": "packet_check", "outcome": "rejected", "code": "stop_reason_doesnt_fit"} in tools.trace
def test_rule_and_schema_refusals_share_one_budget_of_three():
    replies = [tool_reply(search()), tool_reply(read()),
               tool_reply(bad_submit()),                                                   # schema: 1
               tool_reply(submit(stop_reason="no_results")),                               # rule: 2
               tool_reply(submit(stop_reason="conflict")),                                 # rule: 3
               tool_reply(submit(stop_reason="cap_tools"))]                                # rule: the fourth stops it
    result, _, tools, _ = run(replies, caps=Caps(tool_calls=20, model_turns=10, tokens=200000))
    stopped(result, "unusable_output")
    assert [e["code"] for e in tools.trace if e["tool"] == "packet_check"] == ["stop_reason_doesnt_fit"] * 3
def test_citing_an_unread_passage_can_be_fixed_by_reading_it_first():
    cite_unread = submit(support=[{"doc": SPEC, "version": 2, "passage": "p2", "start": 0, "end": 10, "interpretation": "x"}])
    result, _, tools, _ = run([tool_reply(search()), tool_reply(read()), tool_reply(cite_unread), tool_reply(submit())])
    assert result.stop_reason == "packet_submitted"
    assert {"tool": "packet_check", "outcome": "rejected", "code": "cites_a_passage_that_was_not_read"} in tools.trace
