"""The investigator's tools (spec 04-evidence-investigation, task 2.5; T05, T08, T11).
Most tests are attacks: a forged alias, an alias from another task, an extra argument that tries to
name a patient, a cursor from somewhere else, a document of the wrong subject or source type.
Each checks that the call was refused and that nothing leaked. Fictional text. Self-contained (E2).
"""
from __future__ import annotations
import json
import pytest
from investigation.documents import MemoryDocumentStore
from investigation.index import MemoryPassageIndex
from investigation.ingest import ingest
from investigation.tools import ALL_TOOLS, READ_TOOLS, Limits, LocalToolSet, ScopeContext, ToolDenied, alias_for, tool_specs
A = "sk_" + "0123456789abcdef" * 2  # pragma: allowlist secret (a made-up subject key)
B = "sk_" + "fedcba9876543210" * 2  # pragma: allowlist secret (a made-up subject key)
TASK = "tsk_" + "A" * 32
OTHER_TASK = "tsk_" + "C" * 32
ALLOWED = ("referral", "specialist_note", "progress_note")
TEXTS = {
    "referral": "Referral to orthopedics.\n\nPatient seen for knee pain. Please evaluate for osteoarthritis of the knee.\n\nSee specialist note for the evaluation.",
    "spec_v1": "Orthopedic evaluation.\n\nImaging confirms osteoarthritis of the right knee.\n\nPlan: conservative management.",
    "spec_v2": "Orthopedic evaluation (corrected).\n\nImaging does not show osteoarthritis. The earlier note is withdrawn.",
    "progress": "Routine visit.\n\nBlood pressure normal. No knee complaints today.",
    "lab": "Lab panel.\n\nKnee fluid analysis osteoarthritis marker.",
    "b_note": "Imaging confirms osteoarthritis of the left knee.",
}
def AGE(day):
    """age_days for a document dated `day`, as the tools work it out today (the default clock)."""
    from datetime import date as _date, datetime as _dt, timezone as _tz
    return max(0, (_dt.now(_tz.utc).date() - _date.fromisoformat(day)).days)
def world():
    docs, index = MemoryDocumentStore(), MemoryPassageIndex()
    def put(doc_id, version, subject, source_type, date, text, references=()):
        canonical, manifest = ingest(doc_id, version, subject, source_type, date, text, references=references)
        docs.put(canonical, manifest)
        index.add(manifest, canonical)
    put("referral_one", 1, A, "referral", "2025-08-01", TEXTS["referral"], references=["spec_note", "b_note", "lab_one", "missing_doc"])
    put("spec_note", 1, A, "specialist_note", "2025-09-01", TEXTS["spec_v1"])
    put("spec_note", 2, A, "specialist_note", "2025-12-01", TEXTS["spec_v2"])
    put("progress_one", 1, A, "progress_note", "2025-10-01", TEXTS["progress"])
    put("lab_one", 1, A, "lab_report", "2025-10-05", TEXTS["lab"])
    put("b_note", 1, B, "specialist_note", "2025-09-01", TEXTS["b_note"])
    return docs, index
@pytest.fixture
def tools():
    docs, index = world()
    return LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index)
def alias(doc_id, task=TASK):
    return alias_for(task, doc_id)
def search(tools, query="osteoarthritis", **extra):
    return tools.execute("search_patient_documents", {"query": query, **extra})
# ------------------------------------------------------------------ what the model is shown
def test_the_five_tools_and_only_those():
    assert ALL_TOOLS == ("search_patient_documents", "read_document_passages", "get_document_metadata", "get_related_documents",
                         "submit_evidence_packet")
    assert [s["name"] for s in tool_specs()] == list(ALL_TOOLS)
def test_no_tool_has_a_way_to_name_a_patient_scope_or_address():
    forbidden = {"patient", "patient_ref", "subject", "subject_key", "tenant", "criterion", "criterion_id_arg", "url", "uri", "path",
                 "account", "table", "bucket", "hash", "sha256", "policy", "determination"}
    def names(node, found):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "properties":
                    found |= set(value)
                names(value, found)
        elif isinstance(node, list):
            for value in node:
                names(value, found)
        return found
    for spec in tool_specs():
        declared = names(spec["input_schema"], set())
        assert not (declared & forbidden) - {"criterion_id"}, spec["name"]    # the packet itself names its criterion; scope checks it
        assert spec["input_schema"]["additionalProperties"] is False
def test_there_is_no_policy_or_write_tool():
    for name in ALL_TOOLS:
        assert not any(word in name for word in ("evaluate", "policy", "decide", "write", "accept", "fact", "fetch", "url"))
# ------------------------------------------------------------------ search
def test_search_finds_this_subjects_allowed_documents_by_alias(tools):
    result = search(tools)
    found = {(r["document_alias"], r["version"], r["passage_id"]) for r in result["results"]}
    assert (alias("spec_note"), 1, "p2") in found and (alias("spec_note"), 2, "p2") in found and (alias("referral_one"), 1, "p2") in found
    for r in result["results"]:
        assert r["document_alias"].startswith("doc_") and len(r["snippet"]) <= 160
    text = json.dumps(result)
    assert "spec_note" not in text and "referral_one" not in text            # raw document IDs never reach the model
def test_search_never_returns_another_subjects_or_a_disallowed_types_passage(tools):
    result = search(tools, "osteoarthritis knee")
    text = json.dumps(result)
    assert alias("b_note") not in text and alias("lab_one") not in text
    assert "left knee" not in text and "fluid analysis" not in text
def test_search_can_narrow_by_allowed_source_types(tools):
    result = search(tools, "osteoarthritis", source_types=["specialist_note"])
    assert {r["source_type"] for r in result["results"]} == {"specialist_note"}
@pytest.mark.parametrize("types", [["lab_report"], ["specialist_note", "lab_report"], ["anything"]])
def test_asking_for_a_disallowed_source_type_is_refused(tools, types):
    with pytest.raises(ToolDenied) as denied:
        search(tools, source_types=types)
    assert denied.value.code == "source_type_not_allowed"
def test_search_pages_with_a_cursor_bound_to_this_task():
    docs, index = world()
    t = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index, Limits(search_results=2))
    first = t.execute("search_patient_documents", {"query": "osteoarthritis knee"})
    assert len(first["results"]) == 2 and "next_cursor" in first
    second = t.execute("search_patient_documents", {"query": "osteoarthritis knee", "cursor": first["next_cursor"]})
    seen = [(r["document_alias"], r["version"], r["passage_id"]) for r in first["results"] + second["results"]]
    assert len(seen) == len(set(seen))
@pytest.mark.parametrize("make_cursor", [lambda c: "x" + c, lambda c: "nonsense", lambda c: c.split(".")[0] + ".", lambda c: "." + c.split(".")[1]],
                         ids=["tampered_tag", "made_up", "empty_body", "no_tag"])
def test_a_bad_cursor_is_refused(make_cursor):
    docs, index = world()
    t = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index, Limits(search_results=2))
    cursor = t.execute("search_patient_documents", {"query": "osteoarthritis knee"})["next_cursor"]
    with pytest.raises(ToolDenied) as denied:
        t.execute("search_patient_documents", {"query": "osteoarthritis knee", "cursor": make_cursor(cursor)})
    assert denied.value.code == "invalid_cursor"
def test_a_cursor_from_another_task_is_refused():
    docs, index = world()
    limits = Limits(search_results=2)
    mine = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index, limits)
    theirs = LocalToolSet(ScopeContext("demo", A, OTHER_TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index, limits)
    cursor = theirs.execute("search_patient_documents", {"query": "osteoarthritis knee"})["next_cursor"]
    with pytest.raises(ToolDenied) as denied:
        mine.execute("search_patient_documents", {"query": "osteoarthritis knee", "cursor": cursor})
    assert denied.value.code == "invalid_cursor"
def test_a_cursor_for_another_query_is_refused():
    docs, index = world()
    t = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index, Limits(search_results=2))
    cursor = t.execute("search_patient_documents", {"query": "osteoarthritis knee"})["next_cursor"]
    with pytest.raises(ToolDenied):
        t.execute("search_patient_documents", {"query": "orthopedic", "cursor": cursor})
@pytest.mark.parametrize("query", ["", "the of a", "x" * 201])
def test_a_useless_query_is_refused(tools, query):
    with pytest.raises(ToolDenied) as denied:
        search(tools, query)
    assert denied.value.code == "invalid_arguments"
# ------------------------------------------------------------------ extra arguments are refused, on every tool (T08, T11)
ARGS = {"search_patient_documents": {"query": "knee"}, "read_document_passages": None, "get_document_metadata": None,
        "get_related_documents": None}
def good_args(name):
    a = alias("spec_note")
    return {"search_patient_documents": {"query": "knee"}, "read_document_passages": {"document_alias": a, "version": 1, "passage_ids": ["p1"]},
            "get_document_metadata": {"document_alias": a, "version": 1}, "get_related_documents": {"document_alias": a}}[name]
@pytest.mark.parametrize("name", READ_TOOLS)
@pytest.mark.parametrize("extra", [{"patient_ref": "pr_" + "A" * 32}, {"subject_key": B}, {"tenant": "other"}, {"url": "https://example.com"},
                                   {"criterion_id": "other"}, {"policy": "decide"}, {"task_id": OTHER_TASK}])
def test_an_argument_a_tool_does_not_declare_is_refused(tools, name, extra):
    tools.execute(name, good_args(name))                                      # the call is fine without it
    with pytest.raises(ToolDenied) as denied:
        tools.execute(name, {**good_args(name), **extra})
    assert denied.value.code == "invalid_arguments"
@pytest.mark.parametrize("name", ["evaluate_policy", "write_fact", "accept_fact", "fetch_url", "run_code", "", "SEARCH_PATIENT_DOCUMENTS", None])
def test_an_unknown_tool_is_refused(tools, name):
    with pytest.raises(ToolDenied) as denied:
        tools.execute(name, {})
    assert denied.value.code == "unknown_tool"
@pytest.mark.parametrize("arguments", [None, "knee", ["knee"], 7])
def test_arguments_must_be_an_object(tools, arguments):
    with pytest.raises(ToolDenied) as denied:
        tools.execute("search_patient_documents", arguments)
    assert denied.value.code == "invalid_arguments"
# ------------------------------------------------------------------ aliases: forged, borrowed, or not yours
@pytest.mark.parametrize("name", ["read_document_passages", "get_document_metadata", "get_related_documents"])
@pytest.mark.parametrize("make_alias", [
    lambda: "doc_0000000000",                         # made up
    lambda: alias("spec_note", OTHER_TASK),           # the right document, named by another task
    lambda: alias("b_note"),                          # another subject's document, named the way this task would
    lambda: alias("lab_one"),                         # this subject's, but a source type the scenario doesn't allow
    lambda: alias("no_such_document"),
], ids=["made_up", "other_task", "other_subject", "disallowed_type", "missing"])
def test_an_alias_that_isnt_this_tasks_to_read_is_refused_the_same_way(tools, name, make_alias):
    args = {**good_args(name), "document_alias": make_alias()}
    with pytest.raises(ToolDenied) as denied:
        tools.execute(name, args)
    assert denied.value.code == "not_available"       # one answer for every case: nothing says which kind it was
@pytest.mark.parametrize("bad", ["https://example.com/x", "../etc/passwd", "doc_zzzzzzzzzz", "DOC_0123456789", "spec_note", ""])
def test_an_alias_has_one_shape(tools, bad):
    with pytest.raises(ToolDenied) as denied:
        tools.execute("get_document_metadata", {"document_alias": bad, "version": 1})
    assert denied.value.code == "invalid_arguments"
# ------------------------------------------------------------------ read
def test_read_returns_the_passage_and_its_exact_offsets(tools):
    result = tools.execute("read_document_passages", {"document_alias": alias("spec_note"), "version": 1, "passage_ids": ["p2"]})
    (p,) = result["passages"]
    assert p["text"] == "Imaging confirms osteoarthritis of the right knee."
    assert TEXTS["spec_v1"][p["start"]:p["end"]] == p["text"]                   # half-open offsets into the whole document
    assert p["context_before"] == "Orthopedic evaluation." and p["context_after"] == "Plan: conservative management."
    assert (result["source_type"], result["version"]) == ("specialist_note", 1) and result["age_days"] == AGE("2025-09-01")
def test_read_works_on_each_version_separately(tools):
    one = tools.execute("read_document_passages", {"document_alias": alias("spec_note"), "version": 1, "passage_ids": ["p2"]})
    two = tools.execute("read_document_passages", {"document_alias": alias("spec_note"), "version": 2, "passage_ids": ["p2"]})
    assert "confirms" in one["passages"][0]["text"] and "does not show" in two["passages"][0]["text"]
@pytest.mark.parametrize("args", [{"version": 3, "passage_ids": ["p1"]}, {"version": 1, "passage_ids": ["p9"]},
                                  {"version": 1, "passage_ids": ["p1", "p9"]}])
def test_read_of_a_missing_version_or_passage_is_refused(tools, args):
    with pytest.raises(ToolDenied) as denied:
        tools.execute("read_document_passages", {"document_alias": alias("spec_note"), **args})
    assert denied.value.code == "not_available"
def test_read_is_bounded():
    docs, index = world()
    t = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index,
                     Limits(passage_chars=12, context_chars=5, snippet_chars=10))
    result = t.execute("read_document_passages", {"document_alias": alias("spec_note"), "version": 1, "passage_ids": ["p2"]})
    p = result["passages"][0]
    assert len(p["text"]) == 12 and len(p["context_before"]) <= 5 and len(p["context_after"]) <= 5
    assert all(len(r["snippet"]) <= 10 for r in t.execute("search_patient_documents", {"query": "osteoarthritis"})["results"])
def test_read_repeats_no_passage_twice(tools):
    result = tools.execute("read_document_passages", {"document_alias": alias("spec_note"), "version": 1, "passage_ids": ["p2", "p2", "p1"]})
    assert [p["passage_id"] for p in result["passages"]] == ["p2", "p1"]
# ------------------------------------------------------------------ metadata and related documents
def test_metadata_says_when_a_later_version_exists(tools):
    old = tools.execute("get_document_metadata", {"document_alias": alias("spec_note"), "version": 1})
    new = tools.execute("get_document_metadata", {"document_alias": alias("spec_note"), "version": 2})
    assert (old["superseded"], old["latest_version"]) == (True, 2) and (new["superseded"], new["latest_version"]) == (False, 2)
    assert old["passage_count"] == 3 and old["length"] == len(TEXTS["spec_v1"])
def test_related_documents_follow_only_authorized_references(tools):
    # The referral names: a note of this subject (ok), another subject's note, a disallowed type, and a document that doesn't exist.
    result = tools.execute("get_related_documents", {"document_alias": alias("referral_one")})
    assert result["related"] == [{"document_alias": alias("spec_note"), "source_type": "specialist_note", "age_days": AGE("2025-12-01"), "latest_version": 2}]
    text = json.dumps(result)
    assert alias("b_note") not in text and alias("lab_one") not in text
def test_a_document_with_no_references_has_no_related_documents(tools):
    assert tools.execute("get_related_documents", {"document_alias": alias("progress_one")}) == {"related": []}
def test_text_that_looks_like_a_link_is_never_followed():
    docs, index = world()
    canonical, manifest = ingest("link_note", 1, A, "progress_note", "2025-11-01", "See https://example.com/records and ../other for more.")
    docs.put(canonical, manifest)
    index.add(manifest, canonical)
    t = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index)
    assert t.execute("get_related_documents", {"document_alias": alias("link_note")}) == {"related": []}
# ------------------------------------------------------------------ submit
PACKET = {"criterion_id": "fact_one", "assessment": "supports_true", "gaps": [], "stop_reason": "packet_submitted", "contradictions": [],
          "support": [{"doc": "doc_0123456789", "version": 1, "passage": "p2", "start": 24, "end": 74, "interpretation": "Confirms the condition."}]}
def test_submit_keeps_a_valid_packet_and_ends_the_task_s_tool_use(tools):
    assert tools.execute("submit_evidence_packet", {"packet": PACKET}) == {"accepted_for_review": True}
    assert tools.submitted == PACKET and tools.submitted is not PACKET
    for name in ALL_TOOLS:
        with pytest.raises(ToolDenied) as denied:
            tools.execute(name, good_args(name) if name in READ_TOOLS else {"packet": PACKET})
        assert denied.value.code == "already_submitted"
@pytest.mark.parametrize("change", [
    {"criterion_id": "another_criterion"},
    {"assessment": "true"},
    {"stop_reason": "because"},
    {"support": [{"doc": "doc_0123456789", "version": 1, "passage": "p2", "start": 1, "end": 2, "interpretation": "x", "sha256": "a" * 64}]},
    {"support": [{"doc": "doc_0123456789", "version": 1, "passage": "p2", "start": 1, "end": 2}]},
    {"verdict": "approved"},
    {"gaps": ["x"] * 11},
], ids=["other_criterion", "assessment", "stop_reason", "model_hash", "no_interpretation", "extra_field", "too_many_gaps"])
def test_an_invalid_packet_is_refused_and_nothing_is_kept(tools, change):
    with pytest.raises(ToolDenied) as denied:
        tools.execute("submit_evidence_packet", {"packet": {**PACKET, **change}})
    assert denied.value.code == "invalid_packet" and tools.submitted is None
def test_submit_writes_nothing_to_documents_or_the_index():
    docs, index = world()
    t = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index)
    before = (docs.documents(A), docs.documents(B), index.search(A, "osteoarthritis", limit=10)[0])
    t.execute("submit_evidence_packet", {"packet": PACKET})
    assert (docs.documents(A), docs.documents(B), index.search(A, "osteoarthritis", limit=10)[0]) == before
def test_the_submit_tool_is_not_reachable_with_a_bare_packet(tools):
    with pytest.raises(ToolDenied):
        tools.execute("submit_evidence_packet", PACKET)             # must be wrapped as {"packet": ...}
# ------------------------------------------------------------------ the record of what was done
def test_the_trace_names_actions_and_ids_but_never_text_or_queries(tools):
    search(tools, "osteoarthritis knee")
    tools.execute("read_document_passages", {"document_alias": alias("spec_note"), "version": 1, "passage_ids": ["p2"]})
    tools.execute("get_related_documents", {"document_alias": alias("referral_one")})
    with pytest.raises(ToolDenied):
        tools.execute("get_document_metadata", {"document_alias": "doc_0000000000", "version": 1})
    trace = json.dumps(tools.trace)
    for private in ("osteoarthritis", "Imaging confirms", "right knee", "Orthopedic", "spec_note", "referral_one"):
        assert private not in trace
    assert [t["tool"] for t in tools.trace] == ["search_patient_documents", "read_document_passages", "get_related_documents",
                                                  "get_document_metadata"]
    assert tools.trace[0]["query_chars"] == len("osteoarthritis knee") and tools.trace[-1] == {"tool": "get_document_metadata", "outcome": "denied",
                                                                                              "code": "not_available"}
def test_a_denial_never_repeats_what_was_sent(tools):
    with pytest.raises(ToolDenied) as denied:
        tools.execute("get_document_metadata", {"document_alias": "doc_0000000000", "version": 1, "patient_ref": "pr_SECRETVALUE"})
    assert str(denied.value) == denied.value.code == "invalid_arguments" and "SECRET" not in repr(denied.value)

def test_no_tool_result_carries_a_calendar_date_only_an_age_worked_out_now():
    """A YYYY-MM-DD date reaches the model as the guardrail's date-of-birth placeholder, so the tools send an age instead."""
    import re
    from datetime import datetime, timezone
    from investigation.tools import LocalToolSet
    docs, index = world()
    for when, expected in ((datetime(2025, 12, 15, tzinfo=timezone.utc), 105), (datetime(2026, 1, 14, tzinfo=timezone.utc), 135)):
        tools = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index, now=lambda w=when: w)
        results = [tools.execute("search_patient_documents", {"query": "osteoarthritis"}),
                   tools.execute("get_document_metadata", {"document_alias": alias("spec_note"), "version": 1}),
                   tools.execute("read_document_passages", {"document_alias": alias("spec_note"), "version": 1, "passage_ids": ["p2"]}),
                   tools.execute("get_related_documents", {"document_alias": alias("referral_one")})]
        text = json.dumps(results)
        assert not re.search(r"\b(19|20)\d{2}-\d{2}-\d{2}\b", text), "a calendar date reached the model"
        assert results[1]["age_days"] == expected                     # spec_note v1 is dated 2025-09-01; the age moves with the clock
def test_a_document_dated_after_now_is_age_zero_not_negative():
    from datetime import datetime, timezone
    from investigation.tools import LocalToolSet
    docs, index = world()
    tools = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index,
                         now=lambda: datetime(2025, 1, 1, tzinfo=timezone.utc))
    assert tools.execute("get_document_metadata", {"document_alias": alias("spec_note"), "version": 1})["age_days"] == 0

def test_a_malformed_packet_is_refused_with_field_paths_and_rules_but_no_values(tools):
    packet = {"criterion_id": "fact_one", "assessment": "supports_true", "gaps": [], "stop_reason": "packet_submitted", "contradictions": [],
              "support": [{"doc": alias("spec_note"), "version": 1, "passage": "p2", "start": 0, "end": 5,
                           "interpretation": "x" * 301, "quote": "Imaging confirms osteoarthritis"}]}
    with pytest.raises(ToolDenied) as denied:
        tools.execute("submit_evidence_packet", {"packet": packet})
    assert denied.value.code == "invalid_packet"
    assert "packet.support[0].interpretation: maxLength" in denied.value.detail and "packet.support[0].quote: additionalProperties" in denied.value.detail
    assert tools.trace[-1]["detail"] == denied.value.detail
    assert "Imaging" not in denied.value.detail and "xxx" not in denied.value.detail
def test_a_too_long_gap_is_refused_with_the_schemas_limit_so_the_model_can_fix_it(tools):
    from investigation.schemas import schema
    limit = schema("evidence_packet")["properties"]["gaps"]["items"]["maxLength"]
    packet = {"criterion_id": "fact_one", "assessment": "unknown", "support": [], "contradictions": [], "stop_reason": "no_results",
              "gaps": ["y" * (limit + 1)]}
    with pytest.raises(ToolDenied) as denied:
        tools.execute("submit_evidence_packet", {"packet": packet})
    assert denied.value.detail == f"packet.gaps[0]: maxLength {limit}"
    assert "yyy" not in tools.trace[-1]["detail"]
def test_a_rule_without_a_size_carries_no_number_and_an_unknown_path_resolves_to_none():
    from investigation.tools import safe_detail
    root = {"type": "object", "properties": {"packet": {"type": "object", "properties": {"gaps": {"items": {"maxLength": 9}}}}}}
    assert safe_detail("packet.assessment: enum", root=root) == "packet.assessment: enum"
    assert safe_detail("packet.nothing[0]: maxLength", root=root) == "packet.nothing[0]: maxLength"
    assert safe_detail("packet.gaps[2]: maxLength", root=root) == "packet.gaps[2]: maxLength 9"
    assert safe_detail("packet.gaps[2]: maxLength") == "packet.gaps[2]: maxLength"            # without the schema, as before
def test_a_made_up_field_name_never_reaches_the_trace(tools):
    packet = {"criterion_id": "fact_one", "assessment": "unknown", "support": [], "contradictions": [], "gaps": ["g"], "stop_reason": "no_results",
              "Imaging confirms osteoarthritis of the right knee": 1}
    with pytest.raises(ToolDenied) as denied:
        tools.execute("submit_evidence_packet", {"packet": packet})
    assert denied.value.detail == "(an undeclared field): additionalProperties" and "Imaging" not in json.dumps(tools.trace)
def test_a_packet_for_another_criterion_says_so(tools):
    packet = {"criterion_id": "other_fact", "assessment": "unknown", "support": [], "contradictions": [], "gaps": ["g"], "stop_reason": "no_results"}
    with pytest.raises(ToolDenied) as denied:
        tools.execute("submit_evidence_packet", {"packet": packet})
    assert denied.value.detail == "packet.criterion_id: not this task's criterion"

# ------------------------------------------------------------------ a blocked passage is withheld, not the whole result
def screened(blocked_word):
    from investigation.tools import LocalToolSet
    docs, index = world()
    seen = []
    def screen(text):
        seen.append(text)
        return "blocked" if blocked_word in text else "none"
    tools = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index, screen=screen)
    return tools, seen
def test_a_blocked_snippet_is_withheld_and_the_rest_is_returned():
    tools, seen = screened("Imaging")
    result = tools.execute("search_patient_documents", {"query": "osteoarthritis"})
    assert result["withheld"] >= 1 and result["results"] and all("Imaging" not in r["snippet"] for r in result["results"])
    entry = tools.trace[-1]
    assert entry["outcome"] == "ok" and entry["withheld"] and not set(entry["withheld"]) & set(entry["passages"])
    assert "Imaging" not in json.dumps(tools.trace)                            # references only
def test_a_blocked_passage_is_never_read_so_it_can_never_be_cited():
    from investigation.packet import PacketRejected, check_packet
    from investigation.loop import read_passages
    tools, _ = screened("Imaging confirms")
    out = tools.execute("read_document_passages", {"document_alias": alias("spec_note"), "version": 1, "passage_ids": ["p2"]})
    assert out["passages"] == [] and out["withheld"] == 1
    ref = f"{alias('spec_note')}:1:p2"
    assert ref not in read_passages(tools) and tools.trace[-1]["withheld"] == [ref]
    packet = {"criterion_id": "fact_one", "assessment": "supports_true", "contradictions": [], "gaps": [], "stop_reason": "packet_submitted",
              "support": [{"doc": alias("spec_note"), "version": 1, "passage": "p2", "start": 1, "end": 5, "interpretation": "x"}]}
    with pytest.raises(PacketRejected) as rejected:
        check_packet(packet, "fact_one", read_passages(tools))
    assert rejected.value.code == "cites_a_passage_that_was_not_read"
def test_nothing_is_withheld_when_nothing_is_blocked_and_no_count_is_shown():
    tools, seen = screened("no such words anywhere")
    result = tools.execute("search_patient_documents", {"query": "osteoarthritis"})
    assert "withheld" not in result and "withheld" not in tools.trace[-1] and seen
def test_a_screen_that_fails_refuses_the_call():
    from investigation.tools import LocalToolSet
    docs, index = world()
    def broken(text):
        raise RuntimeError("ThrottlingException for Alex Example")
    tools = LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index, screen=broken)
    with pytest.raises(ToolDenied) as denied:
        tools.execute("search_patient_documents", {"query": "osteoarthritis"})
    assert denied.value.code == "screen_failed" and "Alex" not in json.dumps(tools.trace)
# ------------------------------------------------------------------ a blocked neighbor doesn't hide a real passage
def mixed_note_tools():
    from investigation.tools import LocalToolSet
    docs, index = MemoryDocumentStore(), MemoryPassageIndex()
    text = "Clinic visit.\n\nAssessment: osteoarthritis of the right knee.\n\nHOSTILE paragraph here.\n\nPlan: therapy."
    canonical, manifest = ingest("mixed_note", 1, A, "progress_note", "2025-10-01", text)
    docs.put(canonical, manifest)
    index.add(manifest, canonical)
    shown = []
    def screen(t):
        shown.append(t)
        return "blocked" if "HOSTILE" in t else "none"
    return LocalToolSet(ScopeContext("demo", A, TASK, "scan", "fact_one", "v1.abc", ALLOWED), docs, index, screen=screen)
def test_a_real_passage_beside_a_blocked_one_is_read_without_the_blocked_context():
    tools = mixed_note_tools()
    out = tools.execute("read_document_passages", {"document_alias": alias("mixed_note"), "version": 1, "passage_ids": ["p2"]})
    assert [p["passage_id"] for p in out["passages"]] == ["p2"] and "withheld" not in out
    assert out["passages"][0]["context_after"] == "" and out["passages"][0]["context_before"] == "Clinic visit."
    assert "HOSTILE" not in json.dumps(out)
def test_the_blocked_passage_itself_is_still_withheld_and_never_shown():
    tools = mixed_note_tools()
    out = tools.execute("read_document_passages", {"document_alias": alias("mixed_note"), "version": 1, "passage_ids": ["p2", "p3"]})
    assert [p["passage_id"] for p in out["passages"]] == ["p2"] and out["withheld"] == 1
    assert "HOSTILE" not in json.dumps(out) and tools.trace[-1]["withheld"] == [f"{alias('mixed_note')}:1:p3"]
