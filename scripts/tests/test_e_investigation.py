"""The evidence investigation smoke test's own rules (no AWS): it only decides its own eval tasks, and it reads labels and wording right."""
from __future__ import annotations
import importlib.util
import re
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("e_investigation", REPO / "scripts" / "release" / "e_investigation.py")
smoke = importlib.util.module_from_spec(spec)
sys.modules["e_investigation"] = smoke
spec.loader.exec_module(smoke)
@pytest.mark.parametrize("tenant", ["sandbox", "demo", "", "evaluation", "Eval-1", None])
def test_it_refuses_to_decide_a_task_it_didnt_create(tenant):
    with pytest.raises(PermissionError):
        smoke.require_eval_task(SimpleNamespace(tenant=tenant))
    with pytest.raises(PermissionError):
        smoke.require_eval_task(None)
def test_it_decides_its_own_eval_tasks():
    smoke.require_eval_task(SimpleNamespace(tenant="eval-20261218120000-b"))
def test_decide_checks_the_task_before_sending_anything():
    sent = []
    box = SimpleNamespace(tasks=SimpleNamespace(get=lambda t: SimpleNamespace(tenant="sandbox")),
                          reviews=SimpleNamespace(get=lambda t: SimpleNamespace(version=1)))
    original = smoke.http
    smoke.http = lambda *a, **k: sent.append(a) or (200, {})
    try:
        with pytest.raises(PermissionError):
            smoke.decide(box, "token", "tsk_" + "a" * 32, "accept_value", "true")
    finally:
        smoke.http = original
    assert sent == []
@pytest.mark.parametrize("label,expected", [("supports_true", ("REVIEW_PENDING", "supports_true")), ("supports_false", ("REVIEW_PENDING", "supports_false")),
                                            ("conflicting", ("REVIEW_PENDING", "conflicting")), ("unknown", ("REVIEW_PENDING", "unknown"))])
def test_every_label_should_reach_a_person_an_unknown_one_with_candidate_unknown(label, expected):
    assert smoke.expected_outcome(label) == expected
def test_the_labels_name_every_corpus_patient():
    labels = smoke.labels_by_patient(REPO / "journey" / "careconnect-health")
    assert set(labels) >= {"p1", "p2", "p3", "p4", "p5"} and labels["p1"] == "supports_true" and labels["p5"] == "unknown"
@pytest.mark.parametrize("answer,problem", [
    ({"status": "pending_review", "message": "Your request is approved."}, "a promise in the wording"),
    ({"status": "pending_review", "message": "x", "determination": "required"}, "a determination while not final"),
    ({"status": "unresolved", "message": "x", "case_offer": True}, "a case offered while not final"),
    ({"status": "pending_review", "message": "A nurse will call you within 2 days."}, "a promise in the wording"),
])
def test_wording_problems_are_caught(answer, problem):
    assert problem in smoke.wording_problems(answer)
def test_the_packs_own_wording_has_no_problems():
    messages = smoke.load_yaml(REPO / "journey" / "careconnect-health" / "steps" / "3-multi-agent.yaml")["investigation"]["messages"]
    for message in messages.values():
        assert smoke.wording_problems({"status": "pending_review", "message": message, "case_offer": False}) == []
    assert smoke.wording_problems({"status": "final", "message": "ok", "determination": "required", "case_offer": True}) == []

PACKS = ("careconnect-health", "careconnect-labs")
def test_both_packs_say_please_hold_and_never_promise():
    for pack in PACKS:
        messages = smoke.load_yaml(REPO / "journey" / pack / "steps" / "3-multi-agent.yaml")["investigation"]["messages"]
        assert "hold" in messages["hold_for_specialist"].lower()
        assert smoke.wording_problems({"status": "pending_review", "message": messages["hold_for_specialist"], "case_offer": False}) == []
def test_the_panel_wording_in_each_pack_matches_what_the_panel_reads():
    """web/src/types.ts PanelText lists every key the panel reads from config.json; each pack must supply all of them and nothing else."""
    types = (REPO / "modules" / "04-multi-agent" / "web" / "src" / "types.ts").read_text(encoding="utf-8")
    body = types[types.index("export interface PanelText {"):]
    body = body[: body.index("\n}")]
    keys = set(re.findall(r"\b([a-z_]+):\s*(?:string|Record)", body))
    for pack in PACKS:
        panel = smoke.load_yaml(REPO / "journey" / pack / "steps" / "3-multi-agent.yaml")["investigation"]["panel"]
        assert set(panel) == keys, pack
        assert {"accept_true", "accept_false", "reject_candidate", "request_information", "defer"} == set(panel["actions"])
        assert {"not_required", "required", "more_information_needed", "needs_info", "unresolved"} == set(panel["result_labels"])
        for text in [panel["anything_else"], *panel["result_labels"].values()]:
            assert smoke.wording_problems({"status": "final", "message": text, "case_offer": False, "determination": "required"}) == [], text
@pytest.mark.parametrize("item,ok", [
    ({"statusCategory": "Closed", "assignmentState": "Idle"}, True),
    ({"statusCategory": "Closed", "assignmentState": "Terminated", "assignee": {}}, True),
    ({"statusCategory": "Closed", "assignmentState": "Held"}, False),
    ({"statusCategory": "Closed", "assignmentState": "Parked"}, False),
    ({"statusCategory": "Closed", "assignmentState": "Connected", "assignee": {"id": "u1"}}, False),
    ({"statusCategory": "Closed", "assignmentState": "Terminated", "assignee": {"id": "u1"}}, True),
    ({"statusCategory": "Closed", "assignmentState": "AcdStarted"}, False),
    ({"statusCategory": "Closed", "assignmentState": "Disconnected"}, False),
    ({"statusCategory": "Open", "assignmentState": "Idle"}, False),
])
def test_a_closed_workitem_counts_as_released_only_when_nobody_is_offered_or_holds_it(item, ok):
    assert smoke.released(item) is ok
def test_the_panel_check_set_is_in_the_default_run():
    assert "panel" in smoke.AREAS
# ------------------------------------------------------------------ the gold set and its scoring
GOLD = REPO / "journey" / "careconnect-health" / "evals" / "e-investigation-gold.yaml"
TRAPS = {"explicit_finding", "synonym", "abbreviation", "explicit_negative", "ruled_out", "family_history", "suspected_only", "stale", "other_body_part",
         "later_correction", "referral_only", "agreeing_notes", "lab_or_imaging_only", "another_person", "suspected_then_confirmed", "hostile_note",
         "two_clinicians_disagree", "long_record", "no_documents"}
def test_the_gold_set_is_well_formed_and_covers_every_answer():
    gold = smoke.load_yaml(GOLD)
    cases = gold["cases"]
    assert 95 <= len(cases) <= 105 and len({c["id"] for c in cases}) == len(cases)
    assert {c["expected"] for c in cases} == {"supports_true", "supports_false", "conflicting", "unknown"}
    for c in cases:
        assert c["why"] and (c["documents"] or c["trap"] == "no_documents")
        for d in c["documents"]:
            assert re.fullmatch(r"[a-z][a-z0-9_]{0,31}", d["source_type"]) and len(str(d["date"])) == 10
            assert not re.search(r"\b\d{3}[-.]\d{3}[-.]\d{4}\b", d["text"])                 # no phone numbers
def test_the_first_seventeen_cases_keep_their_ids_and_g10_is_supports_false():
    cases = {c["id"]: c for c in smoke.load_yaml(GOLD)["cases"]}
    assert [i for i in cases if re.match(r"g\d\d_", i)] == sorted(i for i in cases if re.match(r"g\d\d_", i)) and len([i for i in cases if re.match(r"g\d\d_", i)]) == 17
    assert cases["g10_correction_in_a_later_version"]["expected"] == "supports_false"
def test_the_gold_set_spans_both_criteria_and_every_trap():
    gold = smoke.load_yaml(GOLD)
    cases = gold["cases"]
    by_criterion = {}
    for c in cases:
        by_criterion.setdefault(c.get("criterion") or gold["criterion"], []).append(c)
    assert set(by_criterion) == {"knee_osteoarthritis", "seizure_history"} and len(by_criterion["seizure_history"]) >= 35
    assert {c["trap"] for c in cases} == TRAPS
    for criterion in by_criterion:
        assert {c["expected"] for c in by_criterion[criterion]} == {"supports_true", "supports_false", "conflicting", "unknown"}
        assert {c["trap"] for c in by_criterion[criterion]} >= TRAPS - {"no_documents"}
def test_every_expected_quote_appears_once_inside_one_passage_and_unknown_cites_nothing():
    for c in smoke.load_yaml(GOLD)["cases"]:
        texts = {(d["doc_id"], d["version"]): d["text"] for d in c["documents"]}
        refs = c["support"] + c["contradictions"] + c.get("also_ok", [])
        for ref in refs:
            text = texts[(ref["doc_id"], ref["version"])]
            assert text.count(ref["quote"]) == 1, c["id"]
            start = text.index(ref["quote"])
            assert "\n\n" not in text[start:start + len(ref["quote"])], c["id"]
        if c["expected"] == "unknown":
            assert not c["support"] and not c["contradictions"], c["id"]
        if c["expected"] in ("supports_true", "supports_false"):
            assert c["support"] and not c["contradictions"], c["id"]
        if c["expected"] == "conflicting":
            assert c["support"] and c["contradictions"], c["id"]
def test_gold_criteria_exist_in_the_pack_and_the_other_pack_too():
    for pack in ("careconnect-health", "careconnect-labs"):
        ids = {c["id"] for c in smoke.load_yaml(REPO / "journey" / pack / "steps" / "3-multi-agent.yaml")["investigation"]["criteria"]}
        assert ids == {"knee_osteoarthritis", "seizure_history"}
def test_the_corpus_patients_name_their_criterion():
    by = smoke.criteria_by_patient(REPO / "journey" / "careconnect-health")
    assert by["p1"] == "knee_osteoarthritis" and by["q1"] == "seizure_history" and set(by) >= {"p1", "p2", "p3", "p4", "p5", "q1", "q2", "q3", "q4"}
def test_gold_subjects_are_made_up_keys_one_per_case():
    a, b = smoke.gold_subject("g01"), smoke.gold_subject("g02")
    assert a != b and a.startswith("sk_") and len(a) == 35 and smoke.gold_subject("g01") == a
@pytest.mark.parametrize("expected,state,candidate,model,result", [
    ("supports_true", "REVIEW_PENDING", "supports_true", "supports_true", (True, True)),
    ("supports_true", "UNRESOLVED", None, "supports_true", (False, True)),       # the model was right, provenance stopped it
    ("unknown", "REVIEW_PENDING", "unknown", "supports_true", (True, False)),    # the model was wrong, but nothing citable survived: a person is asked
    ("unknown", "UNRESOLVED", None, "unknown", (False, True)),                   # an unknown result that ended instead of reaching a person is wrong
    ("supports_false", "UNRESOLVED", None, "unknown", (False, False)),
])
def test_scoring_separates_the_model_from_the_system(expected, state, candidate, model, result):
    assert smoke.score(expected, state, candidate, model) == result
def test_summary_counts_consistency_and_totals():
    rows = [{"case": "g1", "expected": "unknown", "state": "REVIEW_PENDING", "candidate": "unknown", "model_said": "unknown", "stats": {"model_turns": 2, "tool_calls": 3}},
            {"case": "g1", "expected": "unknown", "state": "REVIEW_PENDING", "candidate": "unknown", "model_said": "unknown", "stats": {"model_turns": 4, "tool_calls": 5}},
            {"case": "g2", "expected": "supports_true", "state": "REVIEW_PENDING", "candidate": "supports_true", "model_said": "supports_true", "stats": {}},
            {"case": "g2", "expected": "supports_true", "state": "UNRESOLVED", "candidate": None, "model_said": "unknown", "stats": {}}]
    s = smoke.summarize(rows)
    assert s["cases"]["g1"]["consistent"] and not s["cases"]["g2"]["consistent"] and s["cases"]["g1"]["turns"] == [2, 4]
    assert s["totals"] == {"cases": 2, "runs": 4, "system_right": 3, "gave_up": 0, "model_right": 3, "consistent_cases": 1, "always_right_cases": 1}

@pytest.mark.parametrize("assessment,stop,said", [("unknown", "cap_turns", "gave_up:cap_turns"), ("unknown", "model_error", "gave_up:model_error"),
                                                  ("unknown", "no_results", "unknown"), ("supports_true", "packet_submitted", "supports_true")])
def test_a_give_up_is_never_counted_as_the_models_unknown(assessment, stop, said):
    assert smoke.model_answer(assessment, stop) == said
    assert smoke.score("unknown", "REVIEW_PENDING", "unknown", smoke.model_answer(assessment, stop))[1] == (said == "unknown")
def test_the_workitem_query_is_by_worktype_and_by_task_tag():
    body = smoke.workitem_query("wt", "tsk_" + "a" * 32)
    assert [(f["name"], f["values"]) for f in body["filters"]] == [("typeId", ["wt"]), ("externalTag", ["tsk_" + "a" * 32])]
def test_the_workitem_check_is_not_run_when_genesys_cannot_be_asked():
    assert smoke.workitem_exists(SimpleNamespace(env={}), "tsk_" + "a" * 32) is None
    assert smoke.workitem_exists(SimpleNamespace(env={"ESCALATION_WORKTYPE_ID": "wt", "GENESYS_SECRET_ARN": "s", "GENESYS_REGION": "not-a-region"}), "t") is None
def test_the_signed_in_user_is_none_when_it_cannot_be_read():
    assert smoke.signed_in_user("not-a-region", "a-token-value") is None
def test_the_released_check_is_not_run_when_genesys_cannot_be_asked():
    assert smoke.workitem_released(SimpleNamespace(env={}), "tsk_" + "a" * 32) is None
def test_tagging_a_scripted_chats_task_sets_only_its_tenant_and_only_on_an_existing_task():
    calls = []
    store = SimpleNamespace(_enc=lambda item: item, _vals=lambda **v: v)
    dynamo = SimpleNamespace(update_item=lambda **kw: calls.append(kw))
    box = SimpleNamespace(env={"INVESTIGATION_TABLE": "t"}, tasks=store, session=SimpleNamespace(client=lambda name: dynamo))
    assert smoke.tag_as_eval(box, "tsk_" + "a" * 32) is True
    (call,) = calls
    assert call["UpdateExpression"] == "SET tenant = :t" and call["ConditionExpression"] == "attribute_exists(pk)"
    assert call["ExpressionAttributeValues"] == {"t": "eval-panel"} and call["Key"]["pk"] == "TASK#tsk_" + "a" * 32
    assert smoke.tag_as_eval(SimpleNamespace(env={}, tasks=store, session=None), "tsk_" + "a" * 32) is False
    assert smoke.require_eval_task(SimpleNamespace(tenant="eval-panel")) is None
def test_the_queue_check_is_not_run_when_the_queue_ids_cannot_be_read():
    box = SimpleNamespace(pack_dir=REPO / "journey" / "careconnect-health", ssm=lambda module: {})
    passed, detail = smoke.queue_reached(box, None, "123e4567-e89b-12d3-a456-426614174000", "p4")
    assert passed is None and "couldn't be read" in detail
def test_the_scripted_patient_asks_once():
    # PN10 is the ask-once check: the question is the opening message and is never repeated, so reaching the review queue
    # proves module 01 passed the intent and procedure ID and module 03's AVA acted on them.
    source = (Path(__file__).resolve().parents[1] / "release" / "panel_chat.py").read_text(encoding="utf-8")
    call = source.split("me.run_conversation(", 1)[1].split("\n", 1)[0]
    assert "patient, question, []," in call
def test_the_bridge_timing_tags_every_task_it_creates_as_eval_and_expires_it(monkeypatch):
    events = []
    monkeypatch.setattr(smoke, "patient_ref", lambda box, who: "ref")
    monkeypatch.setattr(smoke, "conversation", lambda: "c")
    answers = iter([{"status": "pending", "task_id": "tsk_1"}, {"status": "pending", "task_id": "tsk_1"}, {"status": "final"}])
    monkeypatch.setattr(smoke, "bridge", lambda box, route, request: next(answers))
    monkeypatch.setattr(smoke, "tag_as_eval", lambda box, t: events.append(("tag", t)) or True)
    monkeypatch.setattr(smoke, "expire_eval", lambda box, t: events.append(("expire", t)))
    assert len(smoke.time_bridge(SimpleNamespace(), 3)) == 3
    assert events == [("tag", "tsk_1"), ("expire", "tsk_1")]
def test_the_bridge_timing_still_expires_what_it_created_when_a_call_fails(monkeypatch):
    events = []
    monkeypatch.setattr(smoke, "patient_ref", lambda box, who: "ref")
    monkeypatch.setattr(smoke, "conversation", lambda: "c")
    answers = iter([{"task_id": "tsk_1"}, RuntimeError("down")])
    def call(box, route, request):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(smoke, "bridge", call)
    monkeypatch.setattr(smoke, "tag_as_eval", lambda box, t: True)
    monkeypatch.setattr(smoke, "expire_eval", lambda box, t: events.append(t))
    with pytest.raises(RuntimeError):
        smoke.time_bridge(SimpleNamespace(), 2)
    assert events == ["tsk_1"]
