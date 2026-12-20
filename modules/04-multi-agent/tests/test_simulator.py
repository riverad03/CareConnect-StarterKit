"""The local reviewer simulator (spec 04-evidence-investigation, task 4.3). Fictional text. Self-contained (E2)."""
from __future__ import annotations
import pytest
from investigation.simulator import HELP, Simulator, render_view
from stack import AGENT_TOKEN, NURSE_TOKEN, SENTENCE, Stack, script_confirmed, script_correction
def sim(s, token=NURSE_TOKEN):
    lines: list = []
    return Simulator(s.api, token, out=lines.append), lines
def run(simulator, *commands):
    for command in commands:
        simulator.execute(command)
# ------------------------------------------------------------------ what the reviewer sees
def test_list_shows_what_is_assigned_with_a_masked_reference():
    s = Stack()
    task = s.ask(script_confirmed).task
    simulator, out = sim(s)
    run(simulator, "list")
    assert len(out) == 1 and out[0].startswith("1. ") and "fact_one" in out[0] and "proposed: supports_true" in out[0] and "verifier: supported" in out[0]
    assert task.task_id not in out[0]
def test_no_open_reviews_says_so():
    s = Stack()
    simulator, out = sim(s)
    run(simulator, "list")
    assert out == ["no open reviews."]
def test_view_shows_the_passage_with_the_cited_span_marked_and_ai_text_labeled():
    s = Stack()
    s.ask(script_confirmed)
    simulator, out = sim(s)
    run(simulator, "list", "view 1")
    text = out[-1]
    assert f"[[{SENTENCE}]]" in text and "SUPPORTS" in text and "a proposal for you to check, not a fact" in text
    assert "AI-generated: Proposed reading." in text                                        # the model's words, labeled, never a finding
    assert "verifier (AI-generated: second reading, not a decision): supported" in text and "review version 1" in text
def test_a_conflict_shows_both_sides():
    s = Stack()
    s.ask(script_correction)
    simulator, out = sim(s)
    run(simulator, "list", "view 1")
    assert "SUPPORTS" in out[-1] and "CONTRADICTS" in out[-1] and "gap: Which note is current?" in out[-1]
def test_a_verifier_that_could_not_check_is_never_shown_as_a_pass():
    s = Stack(verifier_enabled=False)
    s.ask(script_confirmed)
    simulator, out = sim(s)
    run(simulator, "list", "view 1")
    assert "verifier: NOT CHECKED (disabled). This is not a pass." in out[-1] and "supported (" not in out[-1].split("verifier:")[1]
def test_conflicting_structured_records_say_no_documents_were_searched():
    s = Stack()
    s.ask(script=None, status="conflicting")
    simulator, out = sim(s)
    run(simulator, "list", "view 1")
    assert "no documents were searched" in out[-1] and "facts_conflict" in out[-1]
def test_no_wording_anywhere_in_the_view_says_approved():
    s = Stack()
    s.ask(script_confirmed)
    simulator, out = sim(s)
    run(simulator, "list", "view 1")
    assert "approved" not in out[-1].lower()
# ------------------------------------------------------------------ deciding
def test_accepting_goes_through_the_api_and_the_flow_continues():
    s = Stack()
    task = s.ask(script_confirmed).task
    simulator, out = sim(s)
    run(simulator, "list", "view 1", "accept true The specialist's note confirms the diagnosis.")
    assert out[-1] == "recorded (review version 2)." and s.task(task.task_id).state == "DECIDED"
    assert s.pipeline.result_for(task.task_id)["accepted_value"] == "true"
@pytest.mark.parametrize("command,state,reason", [("reject The note is about the other knee.", "UNRESOLVED", "candidate_rejected"),
                                                  ("info Need the imaging report.", "NEEDS_INFO", "information_requested"),
                                                  ("defer", "UNRESOLVED", "deferred")])
def test_the_other_commands_record_no_value_and_make_no_answer(command, state, reason):
    s = Stack()
    task = s.ask(script_confirmed).task
    simulator, out = sim(s)
    run(simulator, "list", "view 1", command)
    assert out[-1] == "recorded (review version 2)." and (s.task(task.task_id).state, s.tasks.events(task.task_id)[-1]["reason_code"]) == (state, reason)
    assert s.reviews.get(task.task_id).decision_value is None and s.pipeline.result_for(task.task_id) is None
def test_a_decision_needs_a_view_first_and_cannot_be_replayed():
    s = Stack()
    task = s.ask(script_confirmed).task
    simulator, out = sim(s)
    run(simulator, "accept true because")
    assert out[-1].startswith("view a review first") and s.reviews.get(task.task_id).status == "pending"
    run(simulator, "list", "view 1", "accept true because", "accept false because")
    assert out[-2] == "recorded (review version 2)." and out[-1].startswith("view a review first")
    assert s.pipeline.result_for(task.task_id)["accepted_value"] == "true"
def test_a_review_that_changed_since_it_was_viewed_is_refused_not_overwritten():
    s = Stack()
    task = s.ask(script_confirmed).task
    simulator, out = sim(s)
    run(simulator, "list", "view 1")
    s.reviews.assign(task.task_id, expected_version=1, assigned_to="11111111-2222-4333-8444-555555555555")       # it changed under the reviewer (version 2)
    run(simulator, "accept true because")
    assert out[-1] == "refused: stale_review" and s.reviews.get(task.task_id).status == "pending"
@pytest.mark.parametrize("command", ["accept", "accept maybe because", "accept true", "accept true   ", "accept false"])
def test_a_badly_formed_accept_is_a_usage_message_and_writes_nothing(command):
    s = Stack()
    task = s.ask(script_confirmed).task
    simulator, out = sim(s)
    run(simulator, "list", "view 1", command)
    assert out[-1] == "usage: accept true|false <why>" and s.reviews.get(task.task_id).status == "pending"
# ------------------------------------------------------------------ refusals print a code and nothing else
def test_a_caller_without_the_role_gets_a_code_and_no_content():
    s = Stack()
    task = s.ask(script_confirmed).task
    simulator, out = sim(s, AGENT_TOKEN)
    run(simulator, "list", "view " + task.task_id)
    assert out == ["refused: forbidden", "refused: forbidden"] and SENTENCE not in "".join(out)
def test_an_unknown_number_or_id_is_not_found():
    s = Stack()
    s.ask(script_confirmed)
    simulator, out = sim(s)
    run(simulator, "list", "view 9", "view tsk_" + "Z" * 32, "view")
    assert out[1:] == ["refused: not_found"] * 3
def test_no_token_is_unauthenticated():
    s = Stack()
    simulator, out = sim(s, "not-a-token")
    run(simulator, "list")
    assert out == ["refused: unauthenticated"]
# ------------------------------------------------------------------ the loop and the help
def test_help_unknown_and_quit():
    s = Stack()
    simulator, out = sim(s)
    assert simulator.execute("help") and simulator.execute("") and simulator.execute("approve everything")
    assert out[0] == HELP and out[1] == HELP and out[2] == "unknown command. Type help."
    assert "NOT a negative fact" in HELP and simulator.execute("quit") is False and simulator.execute("exit") is False
def test_the_loop_reads_commands_until_quit():
    s = Stack()
    s.ask(script_confirmed)
    lines: list = []
    commands = iter(["list", "view 1", "defer", "quit"])
    Simulator(s.api, NURSE_TOKEN, out=lines.append).loop(read=lambda prompt: next(commands))
    assert lines[0] == HELP and lines[-1] == "recorded (review version 2)."
# ------------------------------------------------------------------ the text goes to the reviewer and nowhere else
def test_nothing_the_reviewer_reads_is_logged(capsys):
    s = Stack()
    s.ask(script_confirmed)
    simulator, out = sim(s)
    run(simulator, "list", "view 1", "accept true A private rationale about this patient.")
    logged = capsys.readouterr().out
    assert SENTENCE in "\n".join(out) and "Proposed reading" in "\n".join(out)          # the reviewer does see the text...
    for private in (SENTENCE, "A private rationale", "Proposed reading", "osteoarthritis"):
        assert private not in logged                                                      # ...and it goes nowhere else
