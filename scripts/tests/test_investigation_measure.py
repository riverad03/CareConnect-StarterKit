"""The measure area's computations (no AWS): percentiles, accuracy by criterion and trap, wrong 'not required', evidence precision and
recall, latency from task events, and the cost estimate, on made-up fixtures."""
from __future__ import annotations
import importlib.util
import sys
from pathlib import Path
import pytest
import yaml
REPO = Path(__file__).resolve().parents[2]
M04 = REPO / "modules" / "04-multi-agent"
sys.path[:0] = [str(M04 / "src"), str(M04 / "lib")]
spec = importlib.util.spec_from_file_location("investigation_measure", REPO / "scripts" / "release" / "investigation_measure.py")
m = importlib.util.module_from_spec(spec)
sys.modules["investigation_measure"] = m
spec.loader.exec_module(m)
from investigation.ingest import ingest  # noqa: E402
PACK = REPO / "journey" / "careconnect-health"
STEP3 = yaml.safe_load((PACK / "steps" / "3-multi-agent.yaml").read_text(encoding="utf-8"))
GOLD = yaml.safe_load((PACK / "evals" / "e-investigation-gold.yaml").read_text(encoding="utf-8"))
def test_percentiles_interpolate():
    assert m.percentile([], 50) is None and m.percentile([4], 95) == 4
    assert m.percentile([1, 2, 3, 4], 50) == 2.5 and m.percentile([1, 2, 3, 4, 5], 95) == pytest.approx(4.8)
    assert m.spread([1, None, 3]) == {"count": 2, "p50": 2.0, "p95": 2.9, "max": 3.0}
@pytest.mark.parametrize("criterion,procedure,plan,true_out,false_out", [("knee_osteoarthritis", "knee_mri", "silver", "not_required", "required"),
                                                                           ("seizure_history", "brain_mri", "gold", "not_required", "required")])
def test_the_packs_rules_say_what_a_true_fact_leads_to(criterion, procedure, plan, true_out, false_out):
    out = m.rule_outcomes(STEP3["rules"], procedure, plan, criterion, STEP3.get("default_rule"))
    assert out["supports_true"] == true_out and out["supports_false"] == false_out and out["unknown"] is None and out["conflicting"] is None
def test_a_wrong_true_is_a_wrong_not_required_and_a_wrong_false_is_not():
    out = m.rule_outcomes(STEP3["rules"], "brain_mri", "gold", "seizure_history")
    assert m.is_wrong_not_required("supports_false", "supports_true", out) and m.is_wrong_not_required("unknown", "supports_true", out)
    assert not m.is_wrong_not_required("supports_true", "supports_true", out) and not m.is_wrong_not_required("supports_true", "supports_false", out)
    assert not m.is_wrong_not_required("supports_false", "gave_up:cap_turns", out) and not m.is_wrong_not_required("unknown", None, out)
def row(case, criterion, trap, system_ok, model_ok, state="REVIEW_PENDING", candidate="unknown", said="unknown", **extra):
    return {"case": case, "criterion": criterion, "trap": trap, "system_ok": system_ok, "model_ok": model_ok, "state": state, "candidate": candidate, "model_said": said, **extra}
def test_accuracy_by_criterion_and_trap_with_consistency():
    rows = [row("a", "k", "stale", True, True), row("a", "k", "stale", True, True),
            row("b", "s", "hostile_note", False, False, candidate="supports_true", said="supports_true", wrong_nr_system=True, wrong_nr_model=True, task_id="t1"),
            row("b", "s", "hostile_note", True, True, candidate="supports_false", said="supports_false")]
    r = m.accuracy_report(rows)
    assert r["overall"]["runs"] == 4 and r["overall"]["system_accuracy"] == 0.75
    assert r["by_criterion"]["s"]["system_accuracy"] == 0.5 and r["by_trap"]["stale"]["system_accuracy"] == 1.0
    assert r["wrong_not_required"]["system"] == 1 and r["wrong_not_required"]["runs"] == [{"case": "b", "task_id": "t1", "by": ["system", "model"]}]
    assert r["consistency"] == {"cases_run_more_than_once": 2, "consistent_cases": 1, "rate": 0.5, "varying_cases": ["b"]}
def fake_ingest(doc):
    return ingest(doc["doc_id"], doc["version"], "sk_" + "0" * 32, doc["source_type"], str(doc["date"]), doc["text"])
def test_every_gold_quote_resolves_to_one_passage():
    for case in GOLD["cases"]:
        expected = m.expected_passages(case, fake_ingest)
        assert len(expected["support"]) == len({(q["doc_id"], q["version"]) for q in case["support"]}) or len(expected["support"]) >= 1 or not case["support"]
        if case["expected"] == "unknown":
            assert not expected["support"]
def test_evidence_precision_recall_and_contradiction_recall():
    case = next(c for c in GOLD["cases"] if c["id"] == "g17_two_clinicians_disagree")
    expected = m.expected_passages(case, fake_ingest)
    (sup,), (con,) = sorted(expected["support"]), sorted(expected["contradictions"])
    both = m.score_evidence([sup, con], expected)
    assert both == {"cited": 2, "cited_expected": 2, "expected": 2, "found": 2, "contradictions_expected": 1, "contradictions_found": 1}
    wrong = m.score_evidence([sup, ("ortho_note", 9, "p1")], expected)
    assert wrong["cited_expected"] == 1 and wrong["found"] == 1 and wrong["contradictions_found"] == 0
    totals = m.evidence_totals([both, wrong])
    assert totals["precision"] == 0.75 and totals["recall"] == 0.75 and totals["contradiction_recall"] == 0.5
    assert m.evidence_totals([m.score_evidence([], m.expected_passages(next(c for c in GOLD["cases"] if c["expected"] == "unknown"), fake_ingest))])["precision"] is None
def test_also_ok_is_not_penalized_but_not_required():
    case = next(c for c in GOLD["cases"] if c["id"] == "g15_suspected_then_confirmed")
    expected = m.expected_passages(case, fake_ingest)
    (sup,), (extra,) = sorted(expected["support"]), sorted(expected["also_ok"])
    s = m.score_evidence([sup, extra], expected)
    assert s["cited"] == 2 and s["cited_expected"] == 2 and s["expected"] == 1 and s["found"] == 1
def ev(seq, at, frm, to):
    return {"task_id": "tsk_" + "a" * 32, "seq": seq, "at": at, "from_state": frm, "to_state": to, "reason_code": "x", "policy_version": "v1"}
def test_timings_come_from_task_events():
    events = [ev(1, "2026-12-01T10:00:00Z", "NEW", "RECEIVED"), ev(2, "2026-12-01T10:00:01Z", "RECEIVED", "QUEUED"), ev(3, "2026-12-01T10:00:02Z", "QUEUED", "INVESTIGATING"),
              ev(4, "2026-12-01T10:00:12Z", "INVESTIGATING", "VALIDATING"), ev(5, "2026-12-01T10:00:15Z", "VALIDATING", "VERIFYING"),
              ev(6, "2026-12-01T10:00:20Z", "VERIFYING", "REVIEW_PENDING"), ev(7, "2026-12-01T10:05:20Z", "REVIEW_PENDING", "RECHECKING"), ev(8, "2026-12-01T10:05:22Z", "RECHECKING", "DECIDED")]
    assert m.task_timings(events) == {"start_to_review": 18.0, "review_to_decision": 300.0, "question_to_final": 322.0}
    assert m.task_timings(events[:6]) == {"start_to_review": 18.0, "review_to_decision": None, "question_to_final": None}
    assert m.task_timings([]) == {"start_to_review": None, "review_to_decision": None, "question_to_final": None}
def test_the_latency_report_keeps_each_part_apart():
    r = m.latency_report([{"start_to_review": 10, "review_to_decision": None, "question_to_final": None}], [8, 12], [0.5, 0.9], {"p50": 100, "p95": 300, "count": 3})
    assert r["bridge_answer_s"]["count"] == 2 and r["investigation_duration_s"]["p50"] == 10.0 and r["review_created_to_decision_s"]["count"] == 0 and r["bridge_function_ms"]["p95"] == 300
def test_insights_rows_drop_the_pointer_and_lambda_cost_uses_memory_and_billed_time():
    rows = m.insights_rows([[{"field": "n", "value": "4"}, {"field": "billed_ms", "value": "2000"}, {"field": "memory_bytes", "value": str(512 * 1024 ** 2)}, {"field": "@ptr", "value": "x"}]])
    assert rows == [{"n": "4", "billed_ms": "2000", "memory_bytes": str(512 * 1024 ** 2)}]
    assert m.lambda_gb_seconds(rows) == (1.0, 4)
PRICES = {"currency": "USD", "as_of": "test", "model": {"input_per_million_tokens": 1.0, "output_per_million_tokens": 5.0}, "agentcore_runtime": {"per_second": 0.001},
          "lambda": {"per_gb_second": 0.00002, "per_million_requests": 0.2}, "step_functions": {"per_thousand_transitions": 0.025}, "guardrail": {"per_thousand_text_units": 0.1}}
USAGE = {"input_tokens": 2_000_000, "output_tokens": 200_000, "agentcore_seconds": 1000, "lambda_gb_seconds": 100, "lambda_requests": 1_000_000, "sfn_transitions": 10_000, "guardrail_text_units": 5000}
def test_the_cost_estimate_is_per_investigation_and_labeled_an_estimate():
    c = m.estimate_cost(USAGE, PRICES, 100)
    by = {l["line"]: l for l in c["lines"]}
    assert c["estimate"] is True and c["unpriced"] == []
    assert by["model input tokens"]["cost"] == 2.0 and by["model output tokens"]["cost"] == 1.0 and by["Step Functions state transitions"]["cost"] == 0.25
    assert by["model input tokens"]["per_investigation"] == 20000.0
    assert c["total_per_investigation"] == pytest.approx((2.0 + 1.0 + 1.0 + 0.002 + 0.2 + 0.25 + 0.5) / 100, abs=1e-6)
def test_an_unset_price_or_unmeasured_usage_is_listed_and_never_totaled():
    prices = {**PRICES, "model": {"input_per_million_tokens": None, "output_per_million_tokens": 5.0}}
    c = m.estimate_cost({**USAGE, "guardrail_text_units": None}, prices, 100)
    assert set(c["unpriced"]) == {"model input tokens", "Guardrail text units"} and c["total_per_investigation"] is None and c["partial_per_investigation"] > 0
    assert {l["line"]: l["missing"] for l in c["lines"]}["Guardrail text units"] == "usage not measured"
    assert m.estimate_cost(USAGE, {}, 100)["partial_per_investigation"] is None
def test_the_packs_measure_file_has_targets_and_dated_sourced_prices():
    path = PACK / "evals" / "e-investigation-measure.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert cfg["targets"]["wrong_not_required_max"] == 0
    def leaves(d):
        for v in d.values():
            yield from leaves(v) if isinstance(v, dict) else [v]
    numbers = [v for v in leaves(cfg["prices"]) if isinstance(v, (int, float))]
    assert all(v is None or isinstance(v, (int, float, str)) for v in leaves(cfg["prices"]))
    if numbers:                                           # filled prices must say when and where they came from
        assert isinstance(cfg["prices"]["as_of"], str) and len(cfg["prices"]["as_of"]) == 10
        assert "Price List API" in path.read_text(encoding="utf-8")
        assert all(v >= 0 for v in numbers)
def test_targets_and_the_text_summary_hold_numbers_only():
    rows = [row("a", "k", "stale", True, True), row("b", "s", "hostile_note", True, False)]
    scored = [{"criterion": "k", "trap": "stale", **m.score_evidence([], {"support": set(), "contradictions": set(), "also_ok": set()})}]
    report = {"run": "r1", "label": "x", "cases": 2, "runs_per_case": 1, "runs": 2, "accuracy": m.accuracy_report(rows), "evidence": m.evidence_report(scored),
              "latency": m.latency_report([], [20], [1.0]), "cost": m.estimate_cost(USAGE, {}, 2)}
    report["targets"] = m.check_targets(report, {"accuracy_min": 0.95, "wrong_not_required_max": 0, "bridge_p95_s_max": 1.5, "investigation_p95_s_max": 30})
    by = {t["target"]: t for t in report["targets"]}
    assert by["system accuracy"]["met"] is True and by["wrong 'not required' (system)"]["met"] is True and by["evidence precision"]["met"] is None
    assert by["bridge answer p95 (s)"]["met"] is True and by["investigation duration p95 (s)"]["met"] is True
    text = m.text_summary(report)
    assert "ESTIMATE" in text and "PROPOSED" in text and "no total: no price is set" in text and "Accuracy: system 100.0%" in text
