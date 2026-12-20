"""Test doubles for the investigation flow (spec 04-evidence-investigation, task 2.7).
ScriptedInvestigator stands in for the model-driven loop until it exists (task 3.3): it makes a fixed
list of tool calls through the real ToolSet, so everything around it (scope checks, the packet, the
trace, the state machine) is the real code. Counters record every operation a test says must not
happen, so a test can assert "no document was read" and not only "the answer was right".
"""
from __future__ import annotations
import copy
import itertools
import json
from collections import Counter
from typing import Callable, Optional
from careconnect_lib import bedrock
from investigation.engine import StepResult
from investigation.tools import LocalToolSet, ScopeContext, ToolDenied
class Counters(Counter):
    """A Counter that reads as zero for anything not counted."""
    def bump(self, name: str) -> None:
        self[name] += 1
def stop_packet(criterion_id: str, stop_reason: str, gap: str = "The search stopped before anything was found.") -> dict:
    """A packet that says nothing is known. Never a negative."""
    return {"criterion_id": criterion_id, "assessment": "unknown", "support": [], "contradictions": [], "gaps": [gap], "stop_reason": stop_reason}
Step = Callable[[LocalToolSet, list], tuple[str, dict]]
class ScriptedInvestigator:
    """A script of tool calls. Each step is (name, args) or a function of (tools, results so far) returning (name, args)."""
    def __init__(self, script: list, counters: Optional[Counters] = None):
        self.script, self.counters = script, counters if counters is not None else Counters()
    def run(self, tools: LocalToolSet) -> dict:
        self.counters.bump("investigator_runs")
        results: list = []
        try:
            for step in self.script:
                name, args = step(tools, results) if callable(step) else step
                self.counters.bump("tool_calls")
                results.append(tools.execute(name, args))
        except ToolDenied:
            return stop_packet(tools.scope.criterion_id, "tool_denied", "A tool call was refused.")
        return tools.submitted or stop_packet(tools.scope.criterion_id, "no_progress")
def start_handler(task):
    """QUEUED -> INVESTIGATING. A duplicate delivery finds the task elsewhere and does nothing."""
    return StepResult("INVESTIGATING", "started") if task.state == "QUEUED" else None
def investigate_handler(investigator: ScriptedInvestigator, make_tools: Callable, packets) -> Callable:
    """INVESTIGATING -> VALIDATING: run the investigator, keep its packet and trace in protected storage."""
    def handle(task):
        if task.state != "INVESTIGATING":
            return None
        tools = make_tools(task)
        packet = investigator.run(tools)
        packets.put(task.task_id, packet)
        packets.put_trace(task.task_id, tools.trace)
        return StepResult("VALIDATING", "packet_stored")
    return handle
def scope_for(task, source_types) -> ScopeContext:
    return ScopeContext(task.tenant, task.subject_key, task.task_id, task.procedure_id, task.criterion_id, task.policy_version,
                        tuple(source_types))

# ------------------------------------------------------------------ a scripted Bedrock, behind the real governed helper
_ids = itertools.count(1)
def tool_reply(*calls, text="", tokens=(30, 10)) -> dict:
    """A Converse reply in which the model asks for tools: calls are (name, arguments)."""
    content = ([{"text": text}] if text else []) + [
        {"toolUse": {"toolUseId": f"tu_{next(_ids)}", "name": name, "input": args}} for name, args in calls]
    return {"output": {"message": {"role": "assistant", "content": content}}, "stopReason": "tool_use",
            "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1]},
            "ResponseMetadata": {"RequestId": "6b3f9c2d-8e0a-4f4b-9c7d-1e2f3a4b5c6d"}}
def text_reply(text, tokens=(30, 10)) -> dict:
    """The model answers in words and calls no tool."""
    return {"output": {"message": {"role": "assistant", "content": [{"text": text}]}}, "stopReason": "end_turn",
            "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1]},
            "ResponseMetadata": {"RequestId": "6b3f9c2d-8e0a-4f4b-9c7d-1e2f3a4b5c6d"}}
ALLOW = {"action": "NONE", "outputs": [], "assessments": []}
def mask(text):
    return {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": text}],
            "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [{"type": "NAME", "action": "ANONYMIZED"}]}}]}
BLOCK = {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "Blocked."}],
         "assessments": [{"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "action": "BLOCKED"}]}}]}
class FakeBedrock:
    """Stands in for the bedrock-runtime client. replies: Converse replies, or functions of the request, or exceptions.
    guard: a function of the text being checked that returns an ApplyGuardrail response (default: allow)."""
    def __init__(self, replies, guard: Optional[Callable] = None, policy: Optional[Callable] = None):
        self.replies, self.guard, self.policy = list(replies), guard, policy      # policy: answers every request once replies run out
        self.requests: list = []       # every Converse request, as sent
        self.guarded: list = []        # every text sent to ApplyGuardrail
    def converse(self, **request):
        self.requests.append(copy.deepcopy(request))
        reply = self.replies.pop(0) if self.replies else self.policy
        if callable(reply):
            reply = reply(request)
        if isinstance(reply, Exception):
            raise reply
        return reply
    def apply_guardrail(self, **kw):
        text = kw["content"][0]["text"]["text"]
        self.guarded.append(text)
        return self.guard(text) if self.guard else ALLOW
class FakeAuditLog:
    def __init__(self, fail=False):
        self.fail, self.events = fail, []
    def create_log_stream(self, **kw):
        pass
    def put_log_events(self, logGroupName, logStreamName, logEvents):
        if self.fail:
            raise RuntimeError("AccessDenied")
        self.events.extend(json.loads(e["message"]) for e in logEvents)
def governed(fake: FakeBedrock, audit: Optional[FakeAuditLog] = None) -> bedrock.GovernedModel:
    """The real governed helper (guardrail, audit record, tool result checks) over a scripted Bedrock."""
    return bedrock.GovernedModel(client=fake, logs_client=audit or FakeAuditLog(), model_id="us.anthropic.claude-haiku-4-5-20251001-v1:0",
                                 guardrail_id="g1", guardrail_version="3", audit_log_group="/careconnect/test/12-governance/ai-actions",
                                 module="04-multi-agent", deployment="test")
# ------------------------------------------------------------------ who is asking (the Genesys role lookup, scripted)
class FakeRoleLookup:
    """tokens: {token: (user_id, {role names})}. roles_of answers from `current`, which a test can change to revoke a role."""
    def __init__(self, tokens: dict):
        from investigation.roles import Identity
        self._Identity = Identity
        self.tokens = {t: (u, frozenset(r)) for t, (u, r) in tokens.items()}
        self.current = {u: frozenset(r) for (u, r) in self.tokens.values()}
        self.resolved, self.looked_up = 0, 0
    def resolve(self, token):
        from investigation.roles import AuthError
        self.resolved += 1
        if token not in self.tokens:
            raise AuthError()
        user_id, roles = self.tokens[token]
        return self._Identity(user_id, self.current.get(user_id, roles))
    def roles_of(self, user_id):
        self.looked_up += 1
        return self.current.get(user_id)

class FakeParticipation:
    """Who Genesys Cloud would show a conversation to: {(token, conversation_id)} that are an agent on it."""
    def __init__(self):
        self.allowed: set = set()
        self.asked = 0
    def allow(self, token, conversation_id):
        self.allowed.add((token, conversation_id))
    def is_agent_on(self, token, conversation_id, user_id):
        self.asked += 1
        return (token, conversation_id) in self.allowed
