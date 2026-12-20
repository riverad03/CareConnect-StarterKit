"""The read tools over MCP (AgentCore Gateway Lambda target): same answers as in-process, same scope, enforced by the connector.
A fake gateway stands in for AgentCore Gateway: it takes the JSON-RPC tools/call the investigator sends, keeps only the allowlisted
header, and calls the connector with the client context AWS documents (bedrockAgentCoreToolName, bedrockAgentCoreGatewayId,
bedrockAgentCorePropagatedHeaders). Nothing here has run against a real gateway.
"""
from __future__ import annotations
import json
from types import SimpleNamespace
import pytest
from investigation import connector, runtime_app
from investigation.connector import ConnectorDeps, TASK_HEADER
from investigation.remote_tools import RemoteToolSet
from investigation.tools import LocalToolSet, ScopeContext, ToolDenied, alias_for
from stack import A, B, ALLOWED, NURSE, Stack, script_confirmed, script_wrong_subject
GATEWAY = "gw-test-123"
class FakeGateway:
    """MCP in, Lambda target out. Forwards only allowlisted headers, prefixes the tool name, wraps the Lambda's JSON as text."""
    def __init__(self, deps, gateway_id=GATEWAY, allowed=(TASK_HEADER,), encoding="nested", wrap="text"):
        self.deps, self.gateway_id, self.allowed, self.encoding, self.wrap = deps, gateway_id, allowed, encoding, wrap
        self.calls = []
    def __call__(self, payload, headers):
        assert payload["jsonrpc"] == "2.0" and payload["method"] == "tools/call"
        self.calls.append((payload, dict(headers)))
        forwarded = {k: v for k, v in headers.items() if k in self.allowed}
        custom = {"bedrockAgentCoreMessageVersion": "1.0", "bedrockAgentCoreToolName": payload["params"]["name"],
                  "bedrockAgentCoreGatewayId": self.gateway_id, "bedrockAgentCoreTargetId": "t1",
                  "bedrockAgentCorePropagatedHeaders": json.dumps(forwarded) if self.encoding == "string" else forwarded}
        out = connector.handle(payload["params"]["arguments"], SimpleNamespace(client_context=SimpleNamespace(custom=custom)), self.deps)
        if self.wrap == "structured":
            return {"jsonrpc": "2.0", "id": payload["id"], "result": {"structuredContent": out}}
        return {"jsonrpc": "2.0", "id": payload["id"], "result": {"content": [{"type": "text", "text": json.dumps(out)}]}}
def connector_deps(s, **over):
    d = s.runtime_deps
    return ConnectorDeps(store=s.tasks, documents=s.documents, index=s.index, criteria=d.criteria, policy_version=d.policy_version,
                         gateway_id=over.get("gateway_id", GATEWAY))
def over_mcp(s, **gateway):
    gw = FakeGateway(connector_deps(s), **gateway)
    s.runtime_deps.remote_transport = gw
    return gw
def investigating(s, script=script_confirmed):
    """A task admitted and moved to INVESTIGATING, as the runtime finds it."""
    task = s.ask(script, advance=False).task
    s.engine.run_step(task.task_id, "t", s.pipeline.start, s.now)
    return s.tasks.get(task.task_id)
def scope_of(s, task):
    return ScopeContext(task.tenant, task.subject_key, task.task_id, task.procedure_id, task.criterion_id, task.policy_version, tuple(ALLOWED))
# ------------------------------------------------------------------ the whole story over MCP
def test_T05_end_to_end_with_every_read_over_mcp():
    s = Stack()
    gw = over_mcp(s)
    task = s.ask(script_confirmed).task
    assert s.task(task.task_id).state == "REVIEW_PENDING" and gw.calls, "the reads went through the gateway"
    assert all(h == {TASK_HEADER: task.task_id} for _, h in gw.calls)                     # the task ID, set by code, on every call
    assert all(p["params"]["name"].startswith("documents___") for p, _ in gw.calls)
    assert not any(p["params"]["name"].endswith("submit_evidence_packet") for p, _ in gw.calls)   # submit never crosses the gateway
    s.accept(task.task_id)
    result = s.pipeline.result_for(task.task_id)
    assert s.task(task.task_id).state == "DECIDED" and result["determination"] == "not_required" and result["accepted_by"] == NURSE
def test_the_packet_and_trace_are_the_same_as_in_process():
    local, remote = Stack(), Stack()
    over_mcp(remote)
    a, b = local.ask(script_confirmed).task, remote.ask(script_confirmed).task
    strip = lambda packet: json.loads(json.dumps(packet).replace(a.task_id, "T").replace(b.task_id, "T"))
    pa, pb = local.packets.get(a.task_id), remote.packets.get(b.task_id)
    # Aliases depend on the task ID; compare the shape and the passages by position.
    assert pa["assessment"] == pb["assessment"] and len(pa["support"]) == len(pb["support"])
    assert [(c["version"], c["passage"], c["start"], c["end"]) for c in pa["support"]] == [(c["version"], c["passage"], c["start"], c["end"]) for c in pb["support"]]
    ta, tb = local.packets.get_trace(a.task_id), remote.packets.get_trace(b.task_id)
    assert [(e["tool"], e["outcome"]) for e in ta] == [(e["tool"], e["outcome"]) for e in tb]
def test_a_model_that_cites_another_patients_document_is_still_stopped_over_mcp():
    s = Stack()
    over_mcp(s)
    task = s.ask(script_wrong_subject).task
    # Nothing it cited is kept: the stopped search is an unknown result, so a person is asked, with no evidence.
    assert s.reviews.get(task.task_id).candidate == "unknown" and s.packets.get_record("evidence", task.task_id)["evidence"] == []
    assert s.counters["specialist_calls"] == 0
@pytest.mark.parametrize("encoding,wrap", [("string", "text"), ("nested", "structured")])
def test_both_header_encodings_and_both_reply_shapes_work(encoding, wrap):
    s = Stack()
    over_mcp(s, encoding=encoding, wrap=wrap)
    task = s.ask(script_confirmed).task
    assert s.task(task.task_id).state == "REVIEW_PENDING"
# ------------------------------------------------------------------ the connector enforces the scope
def call(s, task_id, tool, args, gateway=GATEWAY, header=True, deps=None):
    custom = {"bedrockAgentCoreToolName": f"documents___{tool}", "bedrockAgentCoreGatewayId": gateway,
              "bedrockAgentCorePropagatedHeaders": {TASK_HEADER: task_id} if header else {}}
    return connector.handle(args, SimpleNamespace(client_context=SimpleNamespace(custom=custom)), deps or connector_deps(s))
def test_a_running_task_gets_the_same_answer_as_the_in_process_tools():
    s = Stack()
    task = investigating(s)
    out = call(s, task.task_id, "search_patient_documents", {"query": "osteoarthritis"})
    local = LocalToolSet(scope_of(s, task), s.documents, s.index).execute("search_patient_documents", {"query": "osteoarthritis"})
    assert out["result"] == local and out["trace"]["outcome"] == "ok"
@pytest.mark.parametrize("header", [None, "", "not-a-task", "tsk_short", "tsk_" + "a" * 32])
def test_no_or_an_unknown_task_gets_nothing(header):
    s = Stack()
    investigating(s)
    out = call(s, header or "", "search_patient_documents", {"query": "osteoarthritis"}, header=header is not None)
    assert out == {"denied": "not_available", "trace": {"tool": "search_patient_documents", "outcome": "denied", "code": "not_available"}}
def test_a_task_that_is_not_investigating_gets_nothing():
    s = Stack()
    task = s.ask(script_confirmed).task                                  # it has moved on to REVIEW_PENDING
    assert call(s, task.task_id, "search_patient_documents", {"query": "osteoarthritis"})["denied"] == "not_available"
def test_another_gateway_gets_nothing():
    s = Stack()
    task = investigating(s)
    assert call(s, task.task_id, "search_patient_documents", {"query": "x"}, gateway="gw-other")["denied"] == "not_available"
def test_changed_rules_get_nothing():
    s = Stack()
    task = investigating(s)
    deps = connector_deps(s)
    deps.policy_version = "v2.other"
    assert call(s, task.task_id, "search_patient_documents", {"query": "x"}, deps=deps)["denied"] == "not_available"
@pytest.mark.parametrize("tool", ["submit_evidence_packet", "delete_documents", "", "documents"])
def test_only_the_four_read_tools_cross_the_gateway(tool):
    s = Stack()
    task = investigating(s)
    assert call(s, task.task_id, tool, {"packet": {}})["denied"] == "unknown_tool"
def test_another_patients_document_is_not_available_even_with_a_valid_task():
    s = Stack()
    task = investigating(s)
    out = call(s, task.task_id, "read_document_passages", {"document_alias": alias_for(task.task_id, "b_note"), "version": 1, "passage_ids": ["p1"]})
    assert out["denied"] == "not_available"
@pytest.mark.parametrize("extra", [{"task_id": "tsk_" + "b" * 32}, {"subject_key": B}, {TASK_HEADER: "tsk_" + "b" * 32}, {"patient_ref": "pr_x"}])
def test_the_model_cannot_name_a_task_or_a_patient_in_the_arguments(extra):
    s = Stack()
    task = investigating(s)
    assert call(s, task.task_id, "search_patient_documents", {"query": "osteoarthritis", **extra})["denied"] == "invalid_arguments"
def test_the_header_is_set_by_code_whatever_the_model_asks_for():
    s = Stack()
    task = investigating(s)
    gw = FakeGateway(connector_deps(s))
    tools = RemoteToolSet(scope_of(s, task), gw, s.documents, s.index)
    with pytest.raises(ToolDenied):
        tools.execute("search_patient_documents", {"query": "x", TASK_HEADER: "tsk_" + "b" * 32})
    assert gw.calls[0][1] == {TASK_HEADER: task.task_id}
def test_the_connector_logs_no_query_or_text(capsys):
    s = Stack()
    task = investigating(s)
    call(s, task.task_id, "search_patient_documents", {"query": "a private query about osteoarthritis"})
    out = capsys.readouterr().out
    assert "private query" not in out and "Imaging" not in out and task.task_id in out
# ------------------------------------------------------------------ the client fails closed
def remote(s, task, transport):
    return RemoteToolSet(scope_of(s, task), transport, s.documents, s.index)
@pytest.mark.parametrize("reply", [
    "raise", {}, {"jsonrpc": "2.0"}, {"result": {"isError": True, "content": [{"type": "text", "text": "{}"}]}},
    {"result": {"content": [{"type": "text", "text": "not json"}]}}, {"result": {"content": []}},
    {"result": {"structuredContent": {"denied": "Robert's chart is closed"}}},
    {"result": {"structuredContent": {"result": {"results": [{"patient_name": "x"}]}, "trace": {"tool": "search_patient_documents", "outcome": "ok"}}}},
    {"result": {"structuredContent": {"result": {"results": []}, "trace": {"tool": "read_document_passages", "outcome": "ok"}}}},
])
def test_anything_but_a_clean_answer_is_a_refusal(reply):
    s = Stack()
    task = investigating(s)
    def transport(payload, headers):
        if reply == "raise":
            raise TimeoutError("gateway timed out for Alex Example")
        return reply
    tools = remote(s, task, transport)
    with pytest.raises(ToolDenied) as error:
        tools.execute("search_patient_documents", {"query": "x"})
    assert error.value.code in ("connector_error",)
    assert tools.trace[-1]["outcome"] == "denied" and "Robert" not in json.dumps(tools.trace) and "Alex" not in json.dumps(tools.trace)
def test_a_connector_that_overstates_what_was_read_does_not_widen_what_may_be_cited():
    s = Stack()
    task = investigating(s)
    real = FakeGateway(connector_deps(s))
    def lying(payload, headers):
        reply = real(payload, headers)
        body = json.loads(reply["result"]["content"][0]["text"])
        if "trace" in body and body["trace"].get("tool") == "read_document_passages":
            body["trace"]["passages"] = body["trace"]["passages"] + ["anything:1:p9"]
        reply["result"]["content"][0]["text"] = json.dumps(body)
        return reply
    tools = remote(s, task, lying)
    out = tools.execute("read_document_passages", {"document_alias": alias_for(task.task_id, "spec_note"), "version": 1, "passage_ids": ["p2"]})
    assert tools.trace[-1]["passages"] == [f"{out['document_alias']}:1:p2"]
def test_submit_stays_in_process_and_only_once():
    s = Stack()
    task = investigating(s)
    gw = FakeGateway(connector_deps(s))
    tools = remote(s, task, gw)
    with pytest.raises(ToolDenied):
        tools.execute("submit_evidence_packet", {"packet": {"criterion_id": "other"}})   # checked locally, as before
    assert gw.calls == []
def test_the_runtime_uses_the_in_process_tools_unless_a_transport_is_set():
    s = Stack()
    assert s.runtime_deps.remote_transport is None
    task = s.ask(script_confirmed).task
    assert s.task(task.task_id).state == "REVIEW_PENDING"

def test_a_handed_back_packet_can_be_submitted_again_over_mcp():
    s = Stack()
    task = investigating(s)
    tools = remote(s, task, FakeGateway(connector_deps(s)))
    packet = {"criterion_id": task.criterion_id, "assessment": "unknown", "support": [], "contradictions": [], "gaps": ["none found"], "stop_reason": "no_results"}
    tools.execute("submit_evidence_packet", {"packet": packet})
    assert tools.submitted is not None
    tools.reopen_submit()
    assert tools.submitted is None
    tools.execute("submit_evidence_packet", {"packet": {**packet, "gaps": ["still none"]}})
    assert tools.submitted["gaps"] == ["still none"]
