"""The investigation flow up to a stored packet (spec 04-evidence-investigation, tasks 2.7 to 2.9).
Covers T02 (bypass), T03, T04, the first half of T05 and T06 (a packet exists; provenance, verifier and
review come in phases 3 and 4), the conflict route, T10 and the redaction rules. Counters record what
must not happen. Fictional text. Self-contained (E2).
"""
from __future__ import annotations
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from conftest import CONFIG
from fakes import Counters, ScriptedInvestigator, investigate_handler, scope_for, start_handler, stop_packet
from agent.rules import Rules
from investigation import observability, replay as replay_module
from investigation.coordinator import Coordinator, Criterion
from investigation.documents import MemoryDocumentStore, MemoryPacketStore
from investigation.engine import Engine, MemoryDeadLetters
from investigation.index import MemoryPassageIndex
from investigation.ingest import ingest
from investigation.intake import intake
from investigation.tools import LocalToolSet, alias_for
from test_store import store as _store  # noqa: F401  (the memory and DynamoDB store fixture)
NOW = datetime(2026, 10, 27, 14, 0, tzinfo=timezone.utc)
PATIENT = "sk_" + "0123456789abcdef" * 2  # pragma: allowlist secret (a made-up subject key)
NO_DOCUMENTS = "sk_" + "aaaaaaaaaaaaaaaa" * 2  # pragma: allowlist secret (a made-up subject key)
SOURCE_TYPES = ("referral", "specialist_note", "progress_note")
CRITERION = Criterion("fact_one", "scan", "plan_b", freshness_days=365, definition="A made-up definition.", source_types=SOURCE_TYPES)
SENTENCE = "Imaging confirms osteoarthritis of the right knee."
class CountingStore:
    """Delegates to the real store and counts task creations."""
    def __init__(self, inner, counters):
        self.inner, self.counters = inner, counters
    def create(self, **kw):
        self.counters.bump("create_calls")
        return self.inner.create(**kw)
    def __getattr__(self, name):
        return getattr(self.inner, name)
@pytest.fixture
def env(_store, monkeypatch):  # noqa: F811
    counters = Counters()
    original = Rules.decide
    monkeypatch.setattr(Rules, "decide", lambda self, *a, **k: (counters.bump("rules_calls"), original(self, *a, **k))[1])
    counting = CountingStore(_store, counters)
    return SimpleNamespace(counters=counters, store=counting, dead=MemoryDeadLetters(), docs=MemoryDocumentStore(),
                           index=MemoryPassageIndex(), packets=MemoryPacketStore(),
                           coordinator=Coordinator(Rules.from_config(CONFIG), [CRITERION]),
                           engine=Engine(counting, MemoryDeadLetters(), max_attempts=3, lease_seconds=60))
def put(env, doc_id, version, source_type, date, text, subject=PATIENT, references=()):
    canonical, manifest = ingest(doc_id, version, subject, source_type, date, text, references=references)
    env.docs.put(canonical, manifest)
    env.index.add(manifest, canonical)
    return canonical
def statuses(status, as_of="2026-09-01"):
    if status == "missing":
        return []
    return [{"criterion_id": "fact_one", "status": status, "source": "none" if status == "unknown" else "structured",
             "as_of": None if status == "unknown" else as_of}]
def run_intake(env, status="unknown", subject=PATIENT, procedure="scan", plan="plan_b"):
    return intake(env.coordinator, env.engine, tenant="demo", subject_key=subject, procedure_id=procedure, plan_id=plan,
                  statuses=statuses(status), policy_version="v1.abc", now=NOW, ttl_seconds=3600)
def make_tools(env):
    return lambda task: LocalToolSet(scope_for(task, SOURCE_TYPES), env.docs, env.index)
def drive(env, task, script, owner="worker_a", now=NOW):
    investigator = ScriptedInvestigator(script, env.counters)
    env.engine.run_step(task.task_id, owner, start_handler, now)
    env.engine.run_step(task.task_id, owner, investigate_handler(investigator, make_tools(env), env.packets), now)
    return env.store.get(task.task_id)
def search(query):
    return ("search_patient_documents", {"query": query})
def read(doc_id, version, passage="p2"):
    return lambda tools, results: ("read_document_passages", {"document_alias": alias_for(tools.scope.task_id, doc_id), "version": version,
                                                              "passage_ids": [passage]})
def related(doc_id):
    return lambda tools, results: ("get_related_documents", {"document_alias": alias_for(tools.scope.task_id, doc_id)})
def locator(result, interpretation):
    passage = result["passages"][0]
    return {"doc": result["document_alias"], "version": result["version"], "passage": passage["passage_id"], "start": passage["start"],
            "end": passage["end"], "interpretation": interpretation}
# ------------------------------------------------------------------ bypass and the fast path (T02, T03)
def test_T02_an_out_of_scope_procedure_and_plan_keep_the_existing_path_and_touch_nothing(env):
    for procedure, plan in (("scan", "plan_a"), ("surgery", "plan_b"), ("therapy", "plan_c")):
        assert run_intake(env, "unknown", procedure=procedure, plan=plan).kind == "legacy"
    assert env.counters["create_calls"] == env.counters["investigator_runs"] == env.counters["tool_calls"] == 0
    assert env.counters["rules_calls"] == 0
@pytest.mark.parametrize("status,present", [("true", True), ("false", False)])
def test_T03_verified_facts_complete_without_a_task_a_search_or_a_review(env, status, present):
    result = run_intake(env, status)
    assert result.kind == "complete" and result.facts == ({"id": "fact_one", "present": present},) and result.task is None
    assert env.counters["create_calls"] == env.counters["investigator_runs"] == env.counters["tool_calls"] == 0
    assert env.counters["rules_calls"] == 0                 # the specialist runs the rules, not the intake
# ------------------------------------------------------------------ T04: unknown is not a negative
def test_T04_unknown_with_no_documents_stays_unknown_and_decides_nothing(env):
    result = run_intake(env, "unknown", subject=NO_DOCUMENTS)
    assert result.kind == "task" and result.created and result.task.state == "QUEUED"
    task = drive(env, result.task, [search("osteoarthritis knee"),
                                    lambda tools, results: ("submit_evidence_packet", {"packet": stop_packet(
                                        tools.scope.criterion_id, "no_results", "No document mentions the condition.")})])
    packet = env.packets.get(task.task_id)
    assert packet["assessment"] == "unknown" and packet["support"] == [] and packet["stop_reason"] == "no_results"
    assert task.state == "VALIDATING"                       # not DECIDED: the question is still open
    assert "DECIDED" not in [e["to_state"] for e in env.store.events(task.task_id)]
    assert env.counters["rules_calls"] == 0                 # no negative was ever put to the rules
    assert env.packets.get_trace(task.task_id)[0]["results"] == 0
def test_T04_a_missing_status_record_is_unknown_too(env):
    result = run_intake(env, "missing")
    assert result.kind == "task" and result.task.state == "QUEUED" and env.counters["rules_calls"] == 0
def test_a_stale_fact_is_set_aside_and_reported(env):
    result = run_intake(env, "true")
    assert result.kind == "complete"
    old = intake(env.coordinator, env.engine, tenant="demo", subject_key=PATIENT, procedure_id="scan", plan_id="plan_b",
                 statuses=statuses("true", as_of="2024-01-01"), policy_version="v1.abc", now=NOW, ttl_seconds=3600)
    assert old.kind == "task" and old.stale == ("fact_one",)
# ------------------------------------------------------------------ the conflict route (task 2.8)
def test_conflicting_facts_go_straight_to_a_person_with_no_model_or_search(env):
    result = run_intake(env, "conflicting")
    assert result.kind == "task" and result.task.state == "REVIEW_PENDING"
    assert [e["reason_code"] for e in env.store.events(result.task.task_id)][-1] == "conflicting_facts"
    assert env.counters["investigator_runs"] == env.counters["tool_calls"] == 0
    assert env.packets.get(result.task.task_id) is None and env.counters["rules_calls"] == 0
# ------------------------------------------------------------------ the first half of T05 and T06
def test_T05_a_referral_leads_to_the_specialist_note_and_a_packet_is_stored(env):
    put(env, "referral_one", 1, "referral", "2026-08-01", "Referral to orthopedics.\n\nPlease evaluate for osteoarthritis.\n\nSee the specialist note.",
        references=["spec_note"])
    canonical = put(env, "spec_note", 1, "specialist_note", "2026-09-01", f"Orthopedic evaluation.\n\n{SENTENCE}\n\nPlan: conservative care.")
    task = run_intake(env).task
    def submit(tools, results):
        packet = {"criterion_id": tools.scope.criterion_id, "assessment": "supports_true", "contradictions": [], "gaps": [],
                  "stop_reason": "packet_submitted", "support": [locator(results[2], "The specialist confirms the condition.")]}
        return "submit_evidence_packet", {"packet": packet}
    task = drive(env, task, [search("osteoarthritis"), related("referral_one"), read("spec_note", 1), submit])
    packet = env.packets.get(task.task_id)
    (support,) = packet["support"]
    assert canonical[support["start"]:support["end"]] == SENTENCE            # the locator cuts the exact sentence
    assert packet["assessment"] == "supports_true" and task.state == "VALIDATING"
    assert env.counters["rules_calls"] == 0                                  # a proposal, not a fact: nothing reached the rules
    trace = env.packets.get_trace(task.task_id)
    assert [t["tool"] for t in trace] == ["search_patient_documents", "get_related_documents", "read_document_passages", "submit_evidence_packet"]
    assert f"{support['doc']}:1:p2" in json.dumps(trace)
def test_T06_a_later_correction_is_kept_beside_the_note_it_contradicts(env):
    put(env, "spec_note", 1, "specialist_note", "2026-09-01", f"Orthopedic evaluation.\n\n{SENTENCE}")
    put(env, "spec_note", 2, "specialist_note", "2026-12-01", "Orthopedic evaluation (corrected).\n\nImaging does not show osteoarthritis.")
    task = run_intake(env).task
    def submit(tools, results):
        packet = {"criterion_id": tools.scope.criterion_id, "assessment": "conflicting", "gaps": ["Which note is current?"],
                  "stop_reason": "conflict", "support": [locator(results[1], "Confirms the condition.")],
                  "contradictions": [locator(results[2], "A later note says it is not shown.")]}
        return "submit_evidence_packet", {"packet": packet}
    task = drive(env, task, [search("osteoarthritis"), read("spec_note", 1), read("spec_note", 2), submit])
    packet = env.packets.get(task.task_id)
    assert packet["assessment"] == "conflicting" and len(packet["support"]) == 1 and len(packet["contradictions"]) == 1
    assert (packet["support"][0]["version"], packet["contradictions"][0]["version"]) == (1, 2)
    assert task.state == "VALIDATING" and env.counters["rules_calls"] == 0     # both passages kept; nothing decided
def test_a_refused_tool_call_ends_the_investigation_with_an_unknown_packet(env):
    put(env, "spec_note", 1, "specialist_note", "2026-09-01", f"Orthopedic evaluation.\n\n{SENTENCE}")
    task = run_intake(env).task
    forged = lambda tools, results: ("read_document_passages", {"document_alias": "doc_0000000000", "version": 1, "passage_ids": ["p1"]})  # noqa: E731
    task = drive(env, task, [search("osteoarthritis"), forged, read("spec_note", 1)])
    packet = env.packets.get(task.task_id)
    assert (packet["assessment"], packet["stop_reason"], packet["support"]) == ("unknown", "tool_denied", [])
    assert env.counters["tool_calls"] == 2                                       # it stopped at the refusal; the third call never ran
    assert env.packets.get_trace(task.task_id)[-1] == {"tool": "read_document_passages", "outcome": "denied", "code": "not_available"}
# ------------------------------------------------------------------ T10: duplicates
def test_T10_duplicate_deliveries_give_one_task_one_investigation_and_one_packet(env):
    put(env, "spec_note", 1, "specialist_note", "2026-09-01", f"Orthopedic evaluation.\n\n{SENTENCE}")
    first, again = run_intake(env), run_intake(env)
    assert again.task.task_id == first.task.task_id and not again.created
    script = [search("osteoarthritis"), lambda tools, results: ("submit_evidence_packet", {"packet": stop_packet(tools.scope.criterion_id, "no_results")})]
    task = drive(env, first.task, script)
    packet_before = env.packets.get(task.task_id)
    task = drive(env, first.task, script, owner="worker_b")                      # the same two messages delivered again
    assert env.counters["create_calls"] == 2 and env.counters["investigator_runs"] == 1       # two intake calls (one task), one investigation
    assert task.state == "VALIDATING" and env.packets.get(task.task_id) == packet_before
    assert [e["seq"] for e in env.store.events(task.task_id)] == [1, 2, 3, 4, 5]                # no event written twice
def test_T10_a_second_worker_cannot_start_a_step_the_first_is_running(env):
    task = run_intake(env).task
    env.store.acquire_lease(task.task_id, "worker_a", NOW, 60)
    outcome = env.engine.run_step(task.task_id, "worker_b", start_handler, NOW + timedelta(seconds=5))
    assert outcome.status == "busy" and env.store.get(task.task_id).state == "QUEUED"
# ------------------------------------------------------------------ replay and logs hold no text (R14, E14)
def story_env(env):
    put(env, "referral_one", 1, "referral", "2026-08-01", "Referral to orthopedics.\n\nPlease evaluate for osteoarthritis.", references=["spec_note"])
    put(env, "spec_note", 1, "specialist_note", "2026-09-01", f"Orthopedic evaluation.\n\n{SENTENCE}")
    task = run_intake(env).task
    def submit(tools, results):
        return "submit_evidence_packet", {"packet": {"criterion_id": tools.scope.criterion_id, "assessment": "supports_true", "contradictions": [],
                                                     "gaps": [], "stop_reason": "packet_submitted",
                                                     "support": [locator(results[2], "A private interpretation of the note.")]}}
    return drive(env, task, [search("private osteoarthritis query"), related("referral_one"), read("spec_note", 1), submit])
PRIVATE = ["Imaging confirms", "osteoarthritis of the right", "private osteoarthritis query", "A private interpretation", "Orthopedic evaluation",
           "Please evaluate", "referral_one", "spec_note"]
def test_the_replay_shows_the_story_without_any_text(env):
    task = story_env(env)
    story = replay_module.replay(env.store, env.packets, task.task_id)
    assert [e["to"] for e in story["timeline"]] == ["RECEIVED", "CHECKED", "QUEUED", "INVESTIGATING", "VALIDATING"]
    assert story["state"] == "VALIDATING" and story["final"] is False and story["policy_version"] == "v1.abc"
    assert [c["tool"] for c in story["tool_calls"]][:3] == ["search_patient_documents", "get_related_documents", "read_document_passages"]
    assert any(s.endswith(":1:p2") for s in story["sources_accessed"]) and story["denials"] == 0
    assert story["task_ref"] != task.task_id and task.task_id not in json.dumps(story)            # masked
    shown = json.dumps(story) + replay_module.render(story)
    for private in PRIVATE:
        assert private not in shown
def test_a_missing_task_has_no_replay(env):
    assert replay_module.replay(env.store, env.packets, "tsk_" + "Z" * 32) is None
def test_logs_name_ids_and_states_only(env, capsys):
    story_env(env)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    moves = [line for line in lines if line.get("event") == "investigation_move"]
    assert [m["state"] for m in moves] == ["CHECKED", "QUEUED", "INVESTIGATING", "VALIDATING"]
    allowed = set(observability.SAFE_FIELDS) | {"event", "level", "timestamp", "module", "reason_code"}
    for line in lines:
        assert set(line) <= allowed, set(line) - allowed
    for private in PRIVATE:
        assert private not in json.dumps(lines)
def test_anything_not_on_the_allowlist_is_dropped_from_a_log_line(capsys):
    from careconnect_lib import logs
    logs.info("investigation_probe", task_id="tsk_x", query="private osteoarthritis query", excerpt="Imaging confirms", rationale="because")
    line = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert line["task_id"] == "tsk_x" and line["dropped_fields"] == 3
    assert "private" not in json.dumps(line) and "Imaging" not in json.dumps(line)
