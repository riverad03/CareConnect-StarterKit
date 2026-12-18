"""Tests for GovernedModel.converse_turn and structured() in shared/python/careconnect_lib/bedrock.py
(spec 04-evidence-investigation, task 3.2). No AWS calls.
The point of these tests: AWS documents that a guardrail in guardrailConfig does not evaluate toolResult content, so
converse_turn sends every tool result through ApplyGuardrail first. A tool result that isn't cleared never reaches the model.
"""
from __future__ import annotations
import importlib
import json
import sys
import types
from pathlib import Path
import pytest
_pkg = types.ModuleType("shared_cc_lib")
_pkg.__path__ = [str(Path(__file__).resolve().parent.parent / "careconnect_lib")]
sys.modules.setdefault("shared_cc_lib", _pkg)
bedrock = importlib.import_module("shared_cc_lib.bedrock")
config = importlib.import_module("shared_cc_lib.config")
contracts = importlib.import_module("shared_cc_lib.contracts")
DOC_TEXT = "Imaging confirms osteoarthritis of the right knee for Alexandra Testerson."
MASKED_ASSESSMENT = [{"sensitiveInformationPolicy": {"piiEntities": [{"type": "NAME", "action": "ANONYMIZED"}]}}]
BLOCKED_ASSESSMENT = [{"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "action": "BLOCKED"}]}}]
def reply(content, stop="end_turn", trace=None):
    r = {"output": {"message": {"role": "assistant", "content": content}}, "stopReason": stop,
         "usage": {"inputTokens": 40, "outputTokens": 9}, "ResponseMetadata": {"RequestId": "6b3f9c2d-8e0a-4f4b-9c7d-1e2f3a4b5c6d"}}
    if trace is not None:
        r["trace"] = {"guardrail": trace}
    return r
TOOL_CALL = reply([{"text": "Let me look."}, {"toolUse": {"toolUseId": "tu_1", "name": "search_patient_documents", "input": {"query": "knee"}}}],
                  stop="tool_use")
class FakeRuntime:
    """Records the order of every call, so a test can show the guardrail check came before the model call."""
    def __init__(self, replies=None, guard=None, guard_error=None, error=None):
        self.replies = list(replies or [reply([{"text": "done"}])])
        self.guard, self.guard_error, self.error = guard, guard_error, error
        self.calls, self.requests, self.guard_calls = [], [], []
    def apply_guardrail(self, **kw):
        self.calls.append("apply_guardrail")
        self.guard_calls.append(kw)
        if self.guard_error:
            raise self.guard_error
        return self.guard(kw) if self.guard else {"action": "NONE", "outputs": [], "assessments": []}
    def converse(self, **request):
        self.calls.append("converse")
        self.requests.append(request)
        if self.error:
            raise self.error
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
class FakeLogs:
    def __init__(self, fail=False):
        self.fail, self.events = fail, []
    def create_log_stream(self, **kw):
        pass
    def put_log_events(self, logGroupName, logStreamName, logEvents):
        if self.fail:
            raise RuntimeError("AccessDenied")
        self.events.extend(json.loads(e["message"]) for e in logEvents)
def model(runtime=None, audit=None):
    return bedrock.GovernedModel(client=runtime or FakeRuntime(), logs_client=audit or FakeLogs(), model_id="us.anthropic.claude-haiku-4-5-20251001-v1:0",
                                 guardrail_id="g1", guardrail_version="3", audit_log_group="/careconnect/test/12-governance/ai-actions",
                                 module="04-multi-agent", deployment="test")
FIRST = {"role": "user", "text": "Find evidence for the criterion."}
ASSISTANT = {"role": "assistant", "blocks": TOOL_CALL["output"]["message"]["content"]}
def results(text=DOC_TEXT, use_id="tu_1", **extra):
    return {"role": "user", "tool_results": [{"tool_use_id": use_id, "text": text, **extra}]}
TOOLS = [{"name": "search_patient_documents", "description": "Search.", "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}}}]
def turn(m, messages, **kw):
    return m.converse_turn(purpose="evidence_investigation", messages=messages, system="You find evidence.", tools=TOOLS, **kw)
# ------------------------------------------------------------------ the request
def test_first_turn_carries_the_guardrail_the_tools_and_guards_the_message():
    runtime = FakeRuntime([TOOL_CALL])
    result = turn(model(runtime), [FIRST])
    request = runtime.requests[0]
    assert request["guardrailConfig"] == {"guardrailIdentifier": "g1", "guardrailVersion": "3", "trace": "enabled"}
    assert request["messages"] == [{"role": "user", "content": [{"guardContent": {"text": {"text": "Find evidence for the criterion."}}}]}]
    assert request["toolConfig"] == {"tools": [{"toolSpec": {"name": "search_patient_documents", "description": "Search.",
                                                             "inputSchema": {"json": TOOLS[0]["input_schema"]}}}]}
    assert request["system"] == [{"text": "You find evidence."}]
    assert runtime.calls == ["converse"]                                   # no tool results yet, so nothing to check first
    assert result.stop_reason == "tool_use" and result.text == "Let me look."
    assert result.tool_uses == [{"toolUseId": "tu_1", "name": "search_patient_documents", "input": {"query": "knee"}}]
    assert (result.input_tokens, result.output_tokens, result.outcome, result.guardrail) == (40, 9, "ok", "none")
def test_the_models_blocks_can_be_sent_back_as_the_assistant_message():
    runtime = FakeRuntime([TOOL_CALL, reply([{"text": "done"}])])
    m = model(runtime)
    first = turn(m, [FIRST])
    turn(m, [FIRST, {"role": "assistant", "blocks": first.blocks}, results()])
    assert runtime.requests[1]["messages"][1] == {"role": "assistant", "content": TOOL_CALL["output"]["message"]["content"]}
def test_converse_without_tools_sends_no_tool_config():
    runtime = FakeRuntime()
    model(runtime).converse_turn(purpose="evidence_verification", messages=[FIRST])
    assert "toolConfig" not in runtime.requests[0]
# ------------------------------------------------------------------ tool results are checked first
def test_every_tool_result_is_checked_before_the_model_call():
    runtime = FakeRuntime()
    turn(model(runtime), [FIRST, ASSISTANT, results()])
    assert runtime.calls == ["apply_guardrail", "converse"]
    assert runtime.guard_calls == [{"guardrailIdentifier": "g1", "guardrailVersion": "3", "source": "INPUT",
                                    "content": [{"text": {"text": DOC_TEXT}}]}]
    sent = runtime.requests[0]["messages"][2]
    assert sent == {"role": "user", "content": [{"toolResult": {"toolUseId": "tu_1", "content": [{"text": DOC_TEXT}], "status": "success"}}]}
def test_masked_text_replaces_the_original_and_the_original_never_reaches_the_model():
    masked_text = "Imaging confirms osteoarthritis of the right knee for {NAME}."
    runtime = FakeRuntime(guard=lambda kw: {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": masked_text}], "assessments": MASKED_ASSESSMENT})
    result = turn(model(runtime), [FIRST, ASSISTANT, results()])
    assert "Alexandra" not in json.dumps(runtime.requests)
    assert runtime.requests[0]["messages"][2]["content"][0]["toolResult"]["content"] == [{"text": masked_text}]
    assert result.guardrail == "masked" and result.outcome == "ok"
def test_blocked_text_stops_the_turn_and_the_model_is_never_called():
    runtime = FakeRuntime(guard=lambda kw: {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "Blocked."}], "assessments": BLOCKED_ASSESSMENT})
    audit = FakeLogs()
    result = turn(model(runtime, audit), [FIRST, ASSISTANT, results()])
    assert "converse" not in runtime.calls
    assert (result.outcome, result.guardrail, result.stop_reason, result.blocks, result.tool_uses) == ("blocked", "blocked", "guardrail_intervened", [], [])
    assert [(r["outcome"], r["guardrail"]) for r in audit.events] == [("blocked", "blocked")]
def test_an_intervention_with_no_readable_assessment_counts_as_blocked():
    runtime = FakeRuntime(guard=lambda kw: {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": DOC_TEXT}], "assessments": []})
    assert turn(model(runtime), [FIRST, ASSISTANT, results()]).outcome == "blocked" and "converse" not in runtime.calls
def test_masking_that_returns_no_text_is_blocked_not_passed_on():
    runtime = FakeRuntime(guard=lambda kw: {"action": "GUARDRAIL_INTERVENED", "outputs": [], "assessments": MASKED_ASSESSMENT})
    assert turn(model(runtime), [FIRST, ASSISTANT, results()]).outcome == "blocked" and "converse" not in runtime.calls
def test_a_failed_check_raises_and_nothing_is_sent_to_the_model():
    runtime = FakeRuntime(guard_error=RuntimeError("ThrottlingException for Alexandra Testerson"))
    audit = FakeLogs()
    with pytest.raises(RuntimeError):
        turn(model(runtime, audit), [FIRST, ASSISTANT, results()])
    assert "converse" not in runtime.calls
    assert [(r["outcome"], r["error_type"]) for r in audit.events] == [("error", "RuntimeError")]
    assert "Alexandra" not in json.dumps(audit.events)                        # the error message is never recorded
def test_one_blocked_result_among_several_stops_the_whole_turn():
    uses = [{"toolUse": {"toolUseId": f"tu_{i}", "name": "search_patient_documents", "input": {"query": "knee"}}} for i in (1, 2, 3)]
    verdicts = iter([{"action": "NONE", "outputs": [], "assessments": []},
                     {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "x"}], "assessments": BLOCKED_ASSESSMENT},
                     {"action": "NONE", "outputs": [], "assessments": []}])
    runtime = FakeRuntime(guard=lambda kw: next(verdicts))
    batch = {"role": "user", "tool_results": [{"tool_use_id": f"tu_{i}", "text": f"result {i}"} for i in (1, 2, 3)]}
    result = turn(model(runtime), [FIRST, {"role": "assistant", "blocks": uses}, batch])
    assert result.outcome == "blocked" and "converse" not in runtime.calls and len(runtime.guard_calls) == 2   # it stopped at the block
def test_json_results_are_checked_as_text_and_error_status_is_kept():
    runtime = FakeRuntime()
    turn(model(runtime), [FIRST, ASSISTANT, {"role": "user", "tool_results": [{"tool_use_id": "tu_1", "json": {"results": []}, "status": "error"}]}])
    assert runtime.guard_calls[0]["content"] == [{"text": {"text": '{"results":[]}'}}]
    assert runtime.requests[0]["messages"][2]["content"][0]["toolResult"]["status"] == "error"
@pytest.mark.parametrize("text", ["", "x" * 100_001, None, 7])
def test_a_tool_result_must_be_real_text_of_sane_size(text):
    runtime = FakeRuntime()
    with pytest.raises(ValueError):
        turn(model(runtime), [FIRST, ASSISTANT, {"role": "user", "tool_results": [{"tool_use_id": "tu_1", "text": text}]}])
    assert runtime.calls == []
# ------------------------------------------------------------------ tool use and result correlation
def test_a_result_for_a_tool_use_that_wasnt_made_is_refused():
    runtime = FakeRuntime()
    with pytest.raises(ValueError, match="exactly"):
        turn(model(runtime), [FIRST, ASSISTANT, results(use_id="tu_other")])
    assert "converse" not in runtime.calls
def test_a_tool_use_left_unanswered_is_refused():
    runtime = FakeRuntime()
    with pytest.raises(ValueError, match="answered"):
        turn(model(runtime), [FIRST, ASSISTANT])                                       # the last message is a toolUse with no result
    with pytest.raises(ValueError, match="answered"):
        turn(model(runtime), [FIRST, ASSISTANT, {"role": "user", "text": "never mind"}])
    two = {"role": "assistant", "blocks": [{"toolUse": {"toolUseId": f"tu_{i}", "name": "n", "input": {}}} for i in (1, 2)]}
    with pytest.raises(ValueError, match="exactly"):
        turn(model(runtime), [FIRST, two, results(use_id="tu_1")])                     # one of two answered
    assert runtime.requests == []
@pytest.mark.parametrize("blocks", [[{"guardContent": {"text": {"text": "x"}}}], [{"toolResult": {"toolUseId": "a", "content": []}}],
                                    [{"text": "a", "toolUse": {"toolUseId": "a", "name": "n", "input": {}}}], [{"image": {}}], ["text"],
                                    [{"toolUse": {"toolUseId": "a", "name": "n", "input": "not an object"}}], [{"toolUse": {"name": "n", "input": {}}}]])
def test_an_assistant_message_holds_only_text_and_well_formed_tool_uses(blocks):
    runtime = FakeRuntime()
    with pytest.raises(ValueError):
        turn(model(runtime), [FIRST, {"role": "assistant", "blocks": blocks}])
    assert runtime.calls == []
def test_the_first_user_message_still_needs_a_guard_part():
    runtime = FakeRuntime()
    with pytest.raises(ValueError):
        turn(model(runtime), [{"role": "user", "parts": [{"trusted": "only fixed text"}]}])
    with pytest.raises(ValueError):
        turn(model(runtime), [{"role": "someone", "text": "x"}])
    assert runtime.calls == []
# ------------------------------------------------------------------ the audit record
def test_one_audit_record_per_turn_holds_no_text_however_many_results_it_checked():
    audit = FakeLogs()
    uses = [{"toolUse": {"toolUseId": f"tu_{i}", "name": "n", "input": {}}} for i in (1, 2, 3)]
    batch = {"role": "user", "tool_results": [{"tool_use_id": f"tu_{i}", "text": DOC_TEXT} for i in (1, 2, 3)]}
    result = turn(model(FakeRuntime(), audit), [FIRST, {"role": "assistant", "blocks": uses}, batch], conversation_id="123e4567-e89b-12d3-a456-426614174000")
    assert len(audit.events) == 1 and audit.events[0]["record_id"] == result.record_id
    assert audit.events[0]["purpose"] == "evidence_investigation" and audit.events[0]["outcome"] == "ok"
    contracts.validate(bedrock.AI_ACTION_SCHEMA, audit.events[0])
    assert DOC_TEXT not in json.dumps(audit.events) and "Alexandra" not in json.dumps(audit.events)
def test_the_worst_guardrail_outcome_of_the_turn_is_recorded():
    runtime = FakeRuntime(guard=lambda kw: {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "masked"}], "assessments": MASKED_ASSESSMENT})
    audit = FakeLogs()
    turn(model(runtime, audit), [FIRST, ASSISTANT, results()])
    assert audit.events[0]["guardrail"] == "masked"
def test_a_model_error_is_audited_and_raised():
    audit = FakeLogs()
    with pytest.raises(TimeoutError):
        turn(model(FakeRuntime(error=TimeoutError("took too long")), audit), [FIRST])
    assert [(r["outcome"], r["error_type"]) for r in audit.events] == [("error", "TimeoutError")]
def test_if_the_audit_record_cant_be_written_the_reply_is_withheld():
    with pytest.raises(bedrock.AuditWriteError):
        turn(model(FakeRuntime(), FakeLogs(fail=True)), [FIRST])
def test_a_guardrail_block_from_the_model_call_is_a_blocked_turn():
    blocked = reply([{"text": "Sorry, I can't help."}], stop="guardrail_intervened",
                    trace={"inputAssessment": {"g1": {"topicPolicy": {"topics": [{"name": "Diagnosis", "action": "BLOCKED"}]}}}})
    result = turn(model(FakeRuntime([blocked])), [FIRST])
    assert (result.outcome, result.guardrail, result.blocks, result.tool_uses) == ("blocked", "blocked", [], [])
def test_converse_is_unchanged_and_does_not_accept_tool_results():
    runtime = FakeRuntime()
    model(runtime).converse(purpose="unit_test", messages=[{"role": "user", "text": "hello"}])
    assert runtime.calls == ["converse"] and "toolConfig" not in runtime.requests[0]
# ------------------------------------------------------------------ structured output
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["finding"],
          "properties": {"finding": {"type": "string", "enum": ["supported", "contradicted", "insufficient", "uncertain"]}}}
@pytest.mark.parametrize("text", ['{"finding": "supported"}', '  {"finding": "supported"}\n', '```json\n{"finding": "supported"}\n```',
                                  '```\n{"finding": "supported"}\n```'])
def test_structured_accepts_one_json_object_in_plain_or_fenced_form(text):
    assert bedrock.structured(text, SCHEMA) == {"finding": "supported"}
@pytest.mark.parametrize("text", ["", "supported", "The finding is supported.", '{"finding": "supported"', '["supported"]', '"supported"',
                                  '{"finding": "approved"}', '{"finding": "supported", "extra": 1}', '{}', 'Here: {"finding": "supported"}'])
def test_structured_refuses_anything_else_and_never_repairs_or_repeats_it(text):
    with pytest.raises(bedrock.UnusableOutput) as error:
        bedrock.structured(text, SCHEMA)
    assert "supported" not in str(error.value) and "approved" not in str(error.value)
# ------------------------------------------------------------------ each tool result is checked once, not once per turn
def later_turn(text="result text"):
    """A conversation in its third turn: the first result was already sent on the second turn."""
    first = {"role": "assistant", "blocks": [{"toolUse": {"toolUseId": "tu_1", "name": "n", "input": {}}}]}
    second = {"role": "assistant", "blocks": [{"toolUse": {"toolUseId": "tu_2", "name": "n", "input": {}}}]}
    return [FIRST, first, results(text, "tu_1"), second, results("another result", "tu_2")]
def test_an_earlier_tool_result_is_not_checked_again_on_every_later_turn():
    runtime = FakeRuntime()
    m = model(runtime)
    turn(m, later_turn()[:3])                    # turn 2: one result to check
    turn(m, later_turn())                        # turn 3: that result again, and a new one
    assert [c["content"][0]["text"]["text"] for c in runtime.guard_calls] == ["result text", "another result"]
def test_a_cached_masked_verdict_still_counts_and_still_replaces_the_text():
    runtime = FakeRuntime(guard=lambda kw: {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "[masked]"}], "assessments": MASKED_ASSESSMENT})
    audit = FakeLogs()
    m = model(runtime, audit)
    turn(m, later_turn()[:3])
    result = turn(m, later_turn())
    assert len(runtime.guard_calls) == 2 and result.guardrail == "masked" and audit.events[-1]["guardrail"] == "masked"
    assert "result text" not in json.dumps(runtime.requests[-1])
def test_a_cached_block_still_blocks():
    runtime = FakeRuntime(guard=lambda kw: {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "x"}], "assessments": BLOCKED_ASSESSMENT})
    m = model(runtime)
    assert turn(m, later_turn()[:3]).outcome == "blocked"
    assert turn(m, later_turn()[:3]).outcome == "blocked" and len(runtime.guard_calls) == 1 and "converse" not in runtime.calls
def test_a_failed_check_is_never_cached():
    runtime = FakeRuntime(guard_error=RuntimeError("Throttling"))
    m = model(runtime)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            turn(m, later_turn()[:3])
    runtime.guard_error = None
    assert turn(m, later_turn()[:3]).outcome == "ok" and len(runtime.guard_calls) == 3     # tried again each time, then worked
def test_the_cache_is_bounded_and_keys_are_hashes():
    runtime = FakeRuntime()
    m = model(runtime)
    for n in range(bedrock._CHECK_CACHE_SIZE + 5):
        turn(m, [FIRST, ASSISTANT, results(f"distinct result {n}")])
    assert len(m._checked) == bedrock._CHECK_CACHE_SIZE
    assert all(len(k) == 64 and "distinct" not in k for k in m._checked)
    before = len(runtime.guard_calls)
    turn(m, [FIRST, ASSISTANT, results("distinct result 0")])         # the oldest was evicted, so it is checked again
    assert len(runtime.guard_calls) == before + 1

def test_tool_choice_any_is_sent_and_auto_sends_nothing():
    runtime = FakeRuntime([TOOL_CALL, TOOL_CALL])
    m = model(runtime)
    turn(m, [FIRST])
    m.converse_turn(purpose="evidence_investigation", messages=[FIRST], tools=TOOLS, tool_choice="any")
    assert "toolChoice" not in runtime.requests[0]["toolConfig"]
    assert runtime.requests[1]["toolConfig"]["toolChoice"] == {"any": {}}
@pytest.mark.parametrize("choice,tools", [("required", TOOLS), ("any", None), ("", TOOLS)])
def test_a_bad_tool_choice_is_refused(choice, tools):
    runtime = FakeRuntime([TOOL_CALL])
    with pytest.raises(ValueError):
        model(runtime).converse_turn(purpose="evidence_investigation", messages=[FIRST], tools=tools, tool_choice=choice)
    assert runtime.requests == []

def test_screen_gives_the_guardrails_verdict_on_one_text_and_caches_it():
    seen = []
    class Runtime(FakeRuntime):
        def apply_guardrail(self, **kw):
            text = kw["content"][0]["text"]["text"]
            seen.append(text)
            return {"action": "GUARDRAIL_INTERVENED" if "attack" in text else "NONE", "outputs": [],
                    "assessments": [{"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "action": "BLOCKED"}]}}] if "attack" in text else []}
    m = model(Runtime([]))
    assert m.screen("a plain note") == "none" and m.screen("an attack") == "blocked" and m.screen("a plain note") == "none"
    assert seen == ["a plain note", "an attack"]                                   # the repeat came from the cache
