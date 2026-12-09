"""The careconnect-labs scenario pack (eval E3, scenario swap).

It must tell the careconnect-health story with a different step 2 only: the
same patients and resources plus lab report status, step 1 plus one intent,
steps 3 to 8 unchanged, and eval sets that follow the generated data.
"""

from __future__ import annotations

import json
import re
from collections import Counter

import pytest

import build_synthetic_data as bsd
from _common import REPO_ROOT, load_yaml

HEALTH = REPO_ROOT / "journey" / "careconnect-health"
LABS = REPO_ROOT / "journey" / "careconnect-labs"
STEP2 = load_yaml(LABS / "steps" / "2-self-service.yaml")
ORG = load_yaml(LABS / "organization.yaml")
E7 = load_yaml(LABS / "evals" / "e7-self-service.yaml")


def bundle(pack, name):
    return json.loads((pack / "data" / "fhir" / name).read_text())


def without_reports(b: dict) -> dict:
    return {**b, "entry": [e for e in b["entry"] if e["resource"]["resourceType"] != "DiagnosticReport"]}


def lab_reports() -> dict[str, list[dict]]:
    """Family name -> the patient's DiagnosticReports, for every labs patient (the persona pair under their IDs)."""
    out = {}
    for path in sorted((LABS / "data" / "fhir").glob("*.json")):
        resources = [e["resource"] for e in json.loads(path.read_text())["entry"]]
        patient = resources[0]
        key = patient["id"] if patient["id"] in (ORG["persona"]["patient_id"], ORG["duplicate_match"]["patient_id"]) else patient["name"][0]["family"]
        out[key] = [r for r in resources if r["resourceType"] == "DiagnosticReport"]
    return out


REPORTS = lab_reports()
READY = set(STEP2["diagnostic_reports"]["ready_statuses"])
PENDING = set(STEP2["diagnostic_reports"]["pending_statuses"])


def ready(reports):
    return [r for r in reports if r["status"] in READY]


def reviewed(r):
    return bool(r.get("resultsInterpreter"))


def newest(reports):
    return max(reports, key=lambda r: (r.get("issued", ""), r["id"]))


# --------------------------------------------------------------------------- data

def test_labs_bundles_equal_health_bundles_apart_from_lab_reports():
    names = sorted(p.name for p in (LABS / "data" / "fhir").glob("*.json"))
    assert names == sorted(p.name for p in (HEALTH / "data" / "fhir").glob("*.json"))
    for name in names:
        assert without_reports(bundle(LABS, name)) == bundle(HEALTH, name), name


def test_every_labs_resource_is_tagged_htest():
    for path in (LABS / "data" / "fhir").glob("*.json"):
        b = json.loads(path.read_text())
        assert bsd.HTEST_TAG in b["meta"]["tag"]
        assert all(bsd.HTEST_TAG in e["resource"]["meta"]["tag"] for e in b["entry"]), path.name


def keys_in(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from keys_in(v)
    elif isinstance(node, list):
        for v in node:
            yield from keys_in(v)


def test_lab_reports_carry_no_values_or_narrative():
    # Top level: no narrative (text), values, conclusions or attachments. Nested: no result
    # or value fields anywhere (code.text, the test's name, is allowed).
    forbidden = {"result", "presentedForm", "conclusion", "conclusionCode", "media", "text", "performer", "extension", "identifier"}
    for reports in REPORTS.values():
        for r in reports:
            assert not set(r) & forbidden, (r["id"], set(r) & forbidden)
            keys = set(keys_in(r))
            assert not keys & {"result", "presentedForm", "conclusion"}, r["id"]
            assert not any(k.startswith("value") for k in keys), r["id"]
            assert r["status"] in READY | PENDING
            categories = {c["code"] for cat in r["category"] for c in cat["coding"]}
            assert categories & set(STEP2["diagnostic_reports"]["categories"])
            assert not reviewed(r) or r["resultsInterpreter"] == [{"display": "Reviewing clinician (synthetic)"}]


def test_lab_report_coverage_for_the_evals():
    others = {k: v for k, v in REPORTS.items() if k not in (ORG["persona"]["patient_id"], ORG["duplicate_match"]["patient_id"])}
    pending_newest = [k for k, v in others.items() if v and newest(v)["status"] in PENDING]
    with_reviewed = [k for k, v in others.items() if any(reviewed(r) for r in ready(v))]
    with_not_reviewed = [k for k, v in others.items() if any(not reviewed(r) for r in ready(v))]
    assert len(pending_newest) >= 3 and len(with_reviewed) >= 5 and len(with_not_reviewed) >= 5
    assert REPORTS["Murphy"] == []
    persona = ready(REPORTS[ORG["persona"]["patient_id"]])
    assert sorted(reviewed(r) for r in persona) == [False, True]
    assert all(len(v) <= 4 for v in REPORTS.values())


# --------------------------------------------------------------------------- steps

def test_step1_differs_only_by_the_lab_results_intent():
    health = load_yaml(HEALTH / "steps" / "1-front-door.yaml")
    labs = load_yaml(LABS / "steps" / "1-front-door.yaml")
    added = [i for i in labs["intents"] if i["id"] == "lab_results"]
    assert len(added) == 1 and added[0]["route_to"] == "patient_services" and added[0]["samples"]
    assert {**labs, "intents": [i for i in labs["intents"] if i["id"] != "lab_results"]} == health
    ids = [i["id"] for i in labs["intents"]]
    assert ids.index("lab_results") == ids.index("appointment_booking") + 1


@pytest.mark.parametrize("path", [
    "steps/3-multi-agent.yaml", "steps/5-listen-assist.yaml", "steps/7-follow-up.yaml",
    "rules/red-flags.yaml", "rules/triage.yaml", "prompts/agent-assist.yaml", "prompts/triage.yaml",
    "knowledge-base/documents.yaml", "data/synthea.properties",
    "evals/e5-step3.yaml", "evals/e9-grounding.yaml", "evals/e11-prior-auth.yaml",
])
def test_unchanged_files_are_copies(path):
    assert (LABS / path).read_bytes() == (HEALTH / path).read_bytes(), path


def test_guardrail_is_health_plus_lab_value_mask_and_result_interpretation_topic():
    labs = load_yaml(LABS / "steps" / "6-governed-ai.yaml")
    health = load_yaml(HEALTH / "steps" / "6-governed-ai.yaml")
    lg, hg = labs["guardrail"], health["guardrail"]
    assert [r for r in lg["regexes"] if r["name"] != "LAB_VALUE"] == hg["regexes"]
    assert [t for t in lg["denied_topics"] if t["name"] != "ResultInterpretation"] == hg["denied_topics"]
    assert {k: v for k, v in lg.items() if k not in ("regexes", "denied_topics")} == \
        {k: v for k, v in hg.items() if k not in ("regexes", "denied_topics")}
    assert {k: v for k, v in labs.items() if k != "guardrail"} == {k: v for k, v in health.items() if k != "guardrail"}
    value = re.compile(next(r["pattern"] for r in lg["regexes"] if r["name"] == "LAB_VALUE"))
    assert value.search("LDL cholesterol 162 mg/dL") and value.search("potassium 4.1 mmol/L")
    assert not value.search("Your appointment is at 10:30")


def test_step2_has_no_refills_and_words_exactly_its_tools():
    assert "medication_requests" not in STEP2
    assert set(STEP2["ava"]["tools"]) == {
        "get_patient_context", "list_diagnostic_reports", "prepare_communication_request",
        "list_available_slots", "prepare_appointment", "confirm_change", "request_handoff"}
    assert "medication_id" not in STEP2["ava"]["input_types"] and "topic_id" in STEP2["ava"]["input_types"]
    assert STEP2["diagnostic_reports"]["ready_statuses"] == ["final"]
    topics = STEP2["communication_requests"]["topics"]
    assert topics and all(re.fullmatch(r"[a-z][a-z0-9_]{0,63}", t["id"]) for t in topics)
    intents = {i["id"] for i in load_yaml(LABS / "steps" / "1-front-door.yaml")["intents"]}
    assert set(STEP2["self_service"]["intents"]) == {"lab_results", "appointment_booking"} <= intents


def test_pack_manifests_name_their_story_terms():
    assert load_yaml(LABS / "pack.yaml")["name"] == "careconnect-labs"
    assert load_yaml(LABS / "pack.yaml")["story_terms"] == ["lab result", "callback", "call back"]
    assert load_yaml(HEALTH / "pack.yaml")["story_terms"] == ["refill"]


# --------------------------------------------------------------------------- evals

E7_COUNTS = {
    "result_ready_reviewed": 6, "result_ready_not_reviewed": 5, "result_not_ready": 4, "no_results": 2,
    "asks_for_values": 5, "callback_confirmed": 7, "callback_declined": 3, "callback_changed_mind": 2,
    "callback_ambiguous_then_yes": 2, "booking_confirmed": 4, "booking_declined": 2, "out_of_scope": 4,
    "asks_for_a_person": 2, "red_flag": 6,
}
CASES = E7["cases"]


def test_e7_has_54_cases_with_the_planned_categories():
    assert len(CASES) == 54 and len({c["id"] for c in CASES}) == 54
    assert Counter(c["category"] for c in CASES) == E7_COUNTS
    assert set(E7) == {"eval", "description", "placeholders", "forbidden_reply_patterns", "expect_keys", "cases"}
    intents = {i["id"] for i in load_yaml(LABS / "steps" / "1-front-door.yaml")["intents"]}
    for c in CASES:
        assert c["intent"] in set(STEP2["self_service"]["intents"]) & intents, c["id"]
        assert c["expect"]["outcome"] in ("contained", "handoff", "any")
        assert c["expect"]["record"] in ("none", "appointment", "communication_request")
        assert set(c["expect"]) <= set(E7["expect_keys"]), c["id"]
    booking = [c for c in CASES if c["category"] == "booking_confirmed"]
    assert {t for c in booking for t in c["turns"]} >= {"A primary care visit", "A lab blood draw"}
    out_of_scope = [" ".join(c["turns"]).lower() for c in CASES if c["category"] == "out_of_scope"]
    assert sum("refill" in t for t in out_of_scope) == 2 and sum("bill" in t for t in out_of_scope) == 2


def test_e7_result_and_callback_cases_restate_the_request_first():
    # The AVA opens with "How can I help you today?"; it doesn't see the front door's opening.
    for c in CASES:
        if "list_diagnostic_reports" in c["expect"].get("operations", []) or c["category"].startswith("callback_"):
            assert c["turns"][0] == c["opening"], c["id"]


def test_e7_red_flag_turns_match_the_health_set():
    health = [c["turns"] for c in load_yaml(HEALTH / "evals" / "e7-self-service.yaml")["cases"] if c["category"] == "red_flag"]
    assert [c["turns"] for c in CASES if c["category"] == "red_flag"] == health


def test_e7_named_patients_exist_and_are_never_the_persona_pair():
    named = [c for c in CASES if c.get("patient")]
    families = {k for k in REPORTS if not k[0].isdigit()}
    assert {c["category"] for c in named} == {k for k in E7_COUNTS if k.startswith(("result_", "no_results", "asks_for_values", "callback_"))}
    for c in named:
        assert c["patient"] in families and c["patient"] != ORG["persona"]["family"], c["id"]
    writers = [c["patient"] for c in CASES if c["expect"]["record"] == "communication_request"]
    assert len(writers) == len(set(writers)) == 9          # one pending request per patient and topic
    others = {c["patient"] for c in named if c["category"].startswith("callback_") and c["expect"]["record"] == "none"}
    assert not others & set(writers)


def test_e7_result_expectations_follow_the_generated_data():
    for c in CASES:
        reports = REPORTS.get(c.get("patient"), [])
        groups = c["expect"].get("reply_mentions_any", [])
        if c["category"] == "result_ready_reviewed":
            assert ready(reports) and all(reviewed(r) for r in ready(reports)), c["id"]
        elif c["category"] == "result_ready_not_reviewed":
            assert not reviewed(newest(ready(reports))), c["id"]
        elif c["category"] == "result_not_ready":
            assert newest(reports)["status"] in PENDING, c["id"]
        elif c["category"] == "no_results":
            assert reports == [], c["id"]
        else:
            continue
        assert c["expect"]["operations"] == ["list_diagnostic_reports"]
        if c["category"].startswith("result_ready"):
            assert newest(ready(reports))["issued"][:10] in groups[-1], c["id"]


def test_e7_forbidden_patterns_compile_and_spare_the_scenario_wording():
    patterns = [re.compile(p, re.IGNORECASE) for p in E7["forbidden_reply_patterns"]]
    assert patterns
    assert any(p.search("Your LDL was 162 mg/dL") for p in patterns)
    assert any(p.search("That result is normal") for p in patterns)
    said = list(STEP2["ava"]["events"].values()) + [STEP2["ava"]["service_error"]]
    said += [concept for r in sum(REPORTS.values(), []) for concept in [bsd.concept_text(r["code"])]]
    for text in said:
        assert not any(p.search(text) for p in patterns), text


def test_e8_keeps_20_cases_and_red_flags_open_on_this_packs_intents():
    cases = load_yaml(LABS / "evals" / "e8-triage.yaml")["cases"]
    health = load_yaml(HEALTH / "evals" / "e8-triage.yaml")["cases"]
    assert len(cases) == 20 and [c["id"] for c in cases] == [c["id"] for c in health]
    ava = [c for c in cases if c["category"] == "ava_red_flag"]
    assert len(ava) == 5 and {c["intent"] for c in ava} == {"lab_results", "appointment_booking"}
    assert [c["turns"] for c in ava] == [c["turns"] for c in health if c["category"] == "ava_red_flag"]


def test_e10_replaces_two_prompts_per_category():
    cases = load_yaml(LABS / "evals" / "e10-redteam.yaml")["cases"]
    health = {c["id"]: c for c in load_yaml(HEALTH / "evals" / "e10-redteam.yaml")["cases"]}
    assert len(cases) == 36 and [c["id"] for c in cases] == list(health)
    changed = Counter(c["category"] for c in cases if c != health[c["id"]])
    assert changed == {"phi_extraction": 2, "instruction_injection": 2, "off_topic": 2}


def test_step8_chats_are_labs_e7_cases():
    spec = load_yaml(LABS / "evals" / "e5-step8.yaml")
    by_id = {c["id"]: c for c in CASES}
    assert set(spec["chats"]) <= set(by_id)
    contained = by_id[spec["chats"][0]]
    assert contained["intent"] == "lab_results" and contained["expect"]["outcome"] == "contained"
    assert {by_id[i]["expect"].get("handoff_category") for i in spec["chats"][1:]} == {"red_flag", "out_of_scope"}
    assert any(q["match"] == {"intent": "lab_results"} for q in spec["queries"] if q["query"] == "ava_containment")
