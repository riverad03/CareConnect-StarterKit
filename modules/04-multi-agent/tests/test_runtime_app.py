"""The investigator runtime (spec 04-evidence-investigation, task 3.8). Local only: nothing is deployed.
A request is a task ID. The scope comes from the stored task. Fictional text. Self-contained (E2).
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
import boto3
import pytest
from moto import mock_aws
from fakes import FakeAuditLog, FakeBedrock, governed, text_reply, tool_reply
from investigation import runtime_app
from investigation.documents import MemoryPacketStore
from investigation.runtime_app import Deps, investigate
from investigation.settings import Caps
from investigation.store import MemoryTaskStore
from investigation.tools import alias_for
from test_tools import ALLOWED, A, B, TEXTS, world
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
CRITERIA = [{"id": "fact_one", "procedure_id": "scan", "plan_id": "plan_b", "definition": "A made-up definition.", "source_types": list(ALLOWED)}]
SENTENCE = "Imaging confirms osteoarthritis of the right knee."
START = TEXTS["spec_v1"].index(SENTENCE)
PATH = ["CHECKED", "QUEUED", "INVESTIGATING"]
def make_task(store, subject=A, policy="v1.abc", state="INVESTIGATING", criterion="fact_one", plan="plan_b"):
    """A task moved to `state` the way the state machine would."""
    task, _ = store.create(tenant="demo", subject_key=subject, procedure_id="scan", plan_id=plan, criterion_id=criterion,
                           policy_version=policy, now=NOW, ttl_seconds=3600)
    for target in PATH if state != "RECEIVED" else []:
        task = store.update(task.task_id, expected_version=task.version, expected_state=task.state, to_state=target, reason_code="step", now=NOW)
        if target == state:
            break
    return task
def deps(replies=(), policy=None, criteria=None, store=None, packets=None):
    docs, index = world()
    fake = FakeBedrock(replies, policy=policy)
    audit = FakeAuditLog()
    return Deps(store=store or MemoryTaskStore(), documents=docs, index=index, packets=packets or MemoryPacketStore(), model=governed(fake, audit),
                criteria=CRITERIA if criteria is None else criteria, policy_version="v1.abc", caps=Caps(), clock=lambda: 0.0), fake, audit
def read_and_submit(task_id, subject_doc="spec_note"):
    doc = alias_for(task_id, subject_doc)
    packet = {"criterion_id": "fact_one", "assessment": "supports_true", "contradictions": [], "gaps": [], "stop_reason": "packet_submitted",
              "support": [{"doc": doc, "version": 1, "passage": "p2", "start": START, "end": START + len(SENTENCE), "interpretation": "Confirms it."}]}
    return [tool_reply(("search_patient_documents", {"query": "osteoarthritis"})),
            tool_reply(("read_document_passages", {"document_alias": doc, "version": 1, "passage_ids": ["p2"]})),
            tool_reply(("submit_evidence_packet", {"packet": packet}))]
# ------------------------------------------------------------------ the good path
def test_a_task_id_starts_one_investigation_and_the_packet_is_stored_not_returned():
    d, fake, audit = deps()
    task = make_task(d.store)
    d.model = governed(FakeBedrock(read_and_submit(task.task_id)), audit)
    response = investigate({"task_id": task.task_id}, d)
    assert response == {"status": "ok", "task_id": task.task_id, "stop_reason": "packet_submitted", "tool_calls": 3, "model_turns": 3, "tokens": 120}
    assert d.packets.get(task.task_id)["assessment"] == "supports_true" and len(d.packets.get_trace(task.task_id)) == 3
    assert SENTENCE not in json.dumps(response) and "assessment" not in json.dumps(response)
    assert d.store.get(task.task_id).state == "INVESTIGATING"             # the state machine moves the task, not the runtime
def test_the_scope_is_the_stored_tasks_subject_not_anything_in_the_request():
    d, _, audit = deps(policy=lambda request: tool_reply(("search_patient_documents", {"query": "osteoarthritis knee"})))
    task_b = make_task(d.store, subject=B)
    d.caps = Caps(model_turns=2)
    investigate({"task_id": task_b.task_id}, d)
    seen = json.dumps(d.packets.get_trace(task_b.task_id))
    assert alias_for(task_b.task_id, "b_note") in seen and alias_for(task_b.task_id, "spec_note") not in seen        # B's document only
def test_the_models_requests_never_hold_the_subject_the_task_or_a_document_name():
    d, _, audit = deps()
    task = make_task(d.store)
    fake = FakeBedrock(read_and_submit(task.task_id))
    d.model = governed(fake, audit)
    investigate({"task_id": task.task_id}, d)
    for private in (A, task.task_id, "demo", "spec_note", "referral_one"):
        assert private not in json.dumps(fake.requests), private
def test_a_stop_reason_from_the_loop_is_reported_and_the_packet_is_unknown():
    d, _, _ = deps(policy=lambda request: text_reply("done"))
    task = make_task(d.store)
    assert investigate({"task_id": task.task_id}, d)["stop_reason"] == "unusable_output"
    assert d.packets.get(task.task_id)["assessment"] == "unknown"
# ------------------------------------------------------------------ refusals: nothing runs
def refuses(d, payload, reason, fake_calls=0):
    response = investigate(payload, d)
    assert response["status"] == "rejected" and response["reason"] == reason
    assert d.model._client.requests == [] and len(d.model._client.requests) == fake_calls
    return response
@pytest.mark.parametrize("payload", [None, [], "tsk_" + "A" * 32, {}, {"task_id": "demo-task-01"}, {"task_id": 7},
                                     {"task_id": "tsk_" + "A" * 32, "subject_key": "sk_" + "0" * 32},
                                     {"task_id": "tsk_" + "A" * 32, "caps": {"tool_calls": 999}}, {"task_id": "tsk_" + "A" * 32, "criterion_id": "x"}])
def test_a_request_that_is_not_just_a_task_id_is_refused(payload):
    d, _, _ = deps()
    refuses(d, payload, "invalid_request")
def test_an_unknown_task_is_refused():
    d, _, _ = deps()
    refuses(d, {"task_id": "tsk_" + "Z" * 32}, "unknown_task")
@pytest.mark.parametrize("state", ["RECEIVED", "CHECKED", "QUEUED"])
def test_a_task_not_waiting_for_an_investigation_is_a_noop(state):
    d, _, _ = deps()
    task = make_task(d.store, state=state)
    response = investigate({"task_id": task.task_id}, d)
    assert response == {"status": "noop", "task_id": task.task_id, "reason": "wrong_state"} and d.model._client.requests == []
def test_a_task_admitted_under_other_rules_is_not_investigated():
    d, _, _ = deps()
    task = make_task(d.store, policy="v0.old")
    assert refuses(d, {"task_id": task.task_id}, "policy_version_changed")["task_id"] == task.task_id
    assert d.packets.get(task.task_id) is None
@pytest.mark.parametrize("criteria", [[], [{**CRITERIA[0], "plan_id": "plan_a"}], [{**CRITERIA[0], "id": "fact_two"}], [{**CRITERIA[0], "procedure_id": "surgery"}]],
                         ids=["none_listed", "other_plan", "other_criterion", "other_procedure"])
def test_a_criterion_the_scenario_does_not_list_is_refused(criteria):
    d, _, _ = deps(criteria=criteria)
    task = make_task(d.store)
    refuses(d, {"task_id": task.task_id}, "unsupported_criterion")
# ------------------------------------------------------------------ duplicates
def test_a_repeat_delivery_keeps_the_first_packet_and_calls_no_model():
    d, _, audit = deps()
    task = make_task(d.store)
    fake = FakeBedrock(read_and_submit(task.task_id))
    d.model = governed(fake, audit)
    first = investigate({"task_id": task.task_id}, d)
    packet = d.packets.get(task.task_id)
    again = investigate({"task_id": task.task_id}, d)
    assert again == {"status": "ok", "task_id": task.task_id, "stop_reason": "packet_submitted", "reused": True}
    assert len(fake.requests) == 3 and d.packets.get(task.task_id) == packet and first["tool_calls"] == 3
# ------------------------------------------------------------------ what is logged
def test_logs_name_ids_and_outcomes_only(capsys):
    d, _, audit = deps()
    task = make_task(d.store)
    d.model = governed(FakeBedrock(read_and_submit(task.task_id)), audit)
    investigate({"task_id": task.task_id}, d)
    investigate({"task_id": "tsk_" + "Z" * 32}, d)
    out = capsys.readouterr().out
    for private in (SENTENCE, "osteoarthritis", "Imaging", "spec_note", A):
        assert private not in out
# ------------------------------------------------------------------ the entry file
def test_the_entry_file_wires_the_request_to_the_runtime_and_needs_no_settings_to_import(monkeypatch):
    import investigator_main
    d, _, audit = deps()
    task = make_task(d.store)
    d.model = governed(FakeBedrock(read_and_submit(task.task_id)), audit)
    monkeypatch.setattr(runtime_app, "deps_from_env", lambda: d)
    investigator_main._deps = None
    assert investigator_main.invoke({"task_id": task.task_id})["stop_reason"] == "packet_submitted"
    assert investigator_main.invoke({"task_id": "x"})["status"] == "rejected"
    assert hasattr(investigator_main.app, "run")
# ------------------------------------------------------------------ the real stores, on moto
def test_deps_from_env_builds_the_real_stores_and_pins_the_rules_version(monkeypatch):
    for name, value in {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "us-east-1",
                        "INVESTIGATION_TABLE": "investigation", "INVESTIGATION_BUCKET": "investigation-test",
                        "CARECONNECT_AI_MODEL_ID": "us.anthropic.claude-haiku-4-5-20251001-v1:0", "CARECONNECT_GUARDRAIL_ID": "g1",
                        "CARECONNECT_GUARDRAIL_VERSION": "3", "CARECONNECT_AI_AUDIT_LOG_GROUP": "/careconnect/test/12-governance/ai-actions",
                        "CARECONNECT_MODULE": "04-multi-agent", "CARECONNECT_DEPLOYMENT": "test", "INVESTIGATION_ENABLED": "true",
                        "INVESTIGATION_CAP_TOOL_CALLS": "4", "CARECONNECT_AGENT_CONFIG_BUCKET": "config-test",
                        "CARECONNECT_AGENT_CONFIG_KEY": "agent/agent_config.json"}.items():
        monkeypatch.setenv(name, value)
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="config-test")
        s3.put_bucket_versioning(Bucket="config-test", VersioningConfiguration={"Status": "Enabled"})
        version = s3.put_object(Bucket="config-test", Key="agent/agent_config.json", Body=json.dumps({"investigation": {"criteria": CRITERIA}}))["VersionId"]
        monkeypatch.setenv("CARECONNECT_AGENT_CONFIG_VERSION", version)
        built = runtime_app.deps_from_env()
    assert built.policy_version == version and built.criteria == CRITERIA and built.caps.tool_calls == 4
    assert type(built.store).__name__ == "DynamoTaskStore" and type(built.documents).__name__ == "S3DocumentStore"
    assert type(built.index).__name__ == "DynamoPassageIndex" and type(built.packets).__name__ == "S3PacketStore"
def test_the_rules_version_must_be_pinned(monkeypatch):
    monkeypatch.setenv("CARECONNECT_AGENT_CONFIG_BUCKET", "config-test")
    monkeypatch.delenv("CARECONNECT_AGENT_CONFIG_VERSION", raising=False)
    with pytest.raises(RuntimeError, match="pinned"):
        runtime_app.load_investigation_config()
