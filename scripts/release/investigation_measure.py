"""The measure area's computations for module 04's evidence investigation (no AWS, no module code). Imported by e_investigation.py.
Everything here takes plain values (rows from a gold run, task events, Logs Insights rows, a price table) and returns plain values, so
the unit tests can run it on fixtures. IDs, states, counts and seconds only: never document text, quotes or model text.
What each number means:
    accuracy       share of runs whose answer was right, for the system (what reached a person) and for the model (its own packet).
    wrong "not required"   a run whose answer would lead to the determination "not required" when the right answer would not. It is the
                   costly mistake, so the target is 0. Which assessment leads to "not required" is read from the pack's rules, never assumed.
    precision      cited passages that are expected (support, contradictions, or also_ok) / cited passages.
    recall         expected passages that were cited / expected passages (support and contradictions together).
    contradiction recall   expected contradiction passages that were cited (on either side of the packet) / expected contradiction passages.
    latency        seconds, p50 and p95 by linear interpolation between ranked values.
    cost           an ESTIMATE: usage x the price table the pack supplies. A price that is not filled in is reported as not priced, never guessed.
"""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

ASSESSMENTS = ("supports_true", "supports_false", "conflicting", "unknown")


# ----------------------------------------------------------------------------- small statistics
def percentile(values: Iterable[float], p: float) -> Optional[float]:
    """The p-th percentile (0 to 100) by linear interpolation between ranked values. None for no values."""
    ranked = sorted(float(v) for v in values)
    if not ranked:
        return None
    if len(ranked) == 1:
        return ranked[0]
    position = (len(ranked) - 1) * p / 100.0
    low = int(position)
    high = min(low + 1, len(ranked) - 1)
    return ranked[low] + (ranked[high] - ranked[low]) * (position - low)


def ratio(numerator: float, denominator: float) -> Optional[float]:
    return None if not denominator else numerator / denominator


def round_or_none(value: Optional[float], digits: int = 3) -> Optional[float]:
    return None if value is None else round(value, digits)


def spread(values: Iterable[float]) -> dict:
    """count, p50, p95 and max of a list of seconds (None when empty)."""
    values = [v for v in values if v is not None]
    return {"count": len(values), "p50": round_or_none(percentile(values, 50)), "p95": round_or_none(percentile(values, 95)),
            "max": round_or_none(max(values)) if values else None}


# ----------------------------------------------------------------------------- accuracy
def rule_outcomes(rules: dict, procedure_id: str, plan_id: str, fact_id: str, default_rule: Optional[dict] = None) -> dict[str, Optional[str]]:
    """The determination each assessment would lead to for one criterion, read from the pack's rules.
    supports_true leads to the rule's "unless" determination when it names this fact, supports_false to the rule's own; conflicting and
    unknown lead to no determination (a person decides). Example: knee_mri on silver: true -> not_required, false -> required."""
    rule = (rules.get(procedure_id) or {}).get(plan_id) or default_rule or {}
    unless = rule.get("unless") or {}
    true_outcome = unless.get("determination") if unless.get("fact") == fact_id else None
    return {"supports_true": true_outcome, "supports_false": rule.get("determination") if true_outcome else None,
            "conflicting": None, "unknown": None}


def is_wrong_not_required(expected: str, predicted: Optional[str], outcomes: dict[str, Optional[str]]) -> bool:
    """True when the predicted assessment leads to "not required" and the right one does not."""
    return outcomes.get(predicted or "") == "not_required" and outcomes.get(expected) != "not_required"


def _bucket(rows: list[dict], key: Callable[[dict], str]) -> dict[str, dict]:
    groups: dict[str, dict] = {}
    for r in rows:
        g = groups.setdefault(key(r), {"runs": 0, "system_right": 0, "model_right": 0, "wrong_not_required_system": 0, "wrong_not_required_model": 0})
        g["runs"] += 1
        g["system_right"] += bool(r["system_ok"])
        g["model_right"] += bool(r["model_ok"])
        g["wrong_not_required_system"] += bool(r.get("wrong_nr_system"))
        g["wrong_not_required_model"] += bool(r.get("wrong_nr_model"))
    for g in groups.values():
        g["system_accuracy"] = round_or_none(ratio(g["system_right"], g["runs"]))
        g["model_accuracy"] = round_or_none(ratio(g["model_right"], g["runs"]))
    return groups


def consistency(rows: list[dict]) -> dict:
    """Cases whose runs all ended the same way (state, candidate and the model's answer), among cases that ran more than once."""
    outcomes: dict[str, list[tuple]] = {}
    for r in rows:
        outcomes.setdefault(r["case"], []).append((r["state"], r["candidate"], r["model_said"]))
    repeated = {c: o for c, o in outcomes.items() if len(o) > 1}
    same = sum(len(set(o)) == 1 for o in repeated.values())
    return {"cases_run_more_than_once": len(repeated), "consistent_cases": same, "rate": round_or_none(ratio(same, len(repeated))),
            "varying_cases": sorted(c for c, o in repeated.items() if len(set(o)) > 1)}


def accuracy_report(rows: list[dict]) -> dict:
    """rows: one per run, each with case, criterion, trap, system_ok, model_ok, wrong_nr_system, wrong_nr_model (set by the caller)."""
    return {"overall": _bucket(rows, lambda r: "all")["all"] if rows else {},
            "by_criterion": _bucket(rows, lambda r: r["criterion"]), "by_trap": _bucket(rows, lambda r: r["trap"]),
            "consistency": consistency(rows),
            "wrong_not_required": {"system": sum(bool(r.get("wrong_nr_system")) for r in rows), "model": sum(bool(r.get("wrong_nr_model")) for r in rows),
                                   "runs": [{"case": r["case"], "task_id": r.get("task_id"), "by": [w for w in ("system", "model") if r.get(f"wrong_nr_{w}")]}
                                            for r in rows if r.get("wrong_nr_system") or r.get("wrong_nr_model")]}}


# ----------------------------------------------------------------------------- evidence
def locate_passage(doc: dict, quote: str, ingest_fn: Callable[[dict], tuple]) -> tuple[str, int, str]:
    """(doc_id, version, passage id) of the one passage that holds quote. ingest_fn(doc) -> (canonical text, manifest with .passages)."""
    canonical, manifest = ingest_fn(doc)
    if canonical.count(quote) != 1:
        raise ValueError(f"{doc['doc_id']}: a quote must appear exactly once")
    start = canonical.index(quote)
    passage = next((p for p in manifest.passages if p.start <= start < p.end), None)
    if passage is None:
        raise ValueError(f"{doc['doc_id']}: a quote must sit inside one passage")
    return (doc["doc_id"], doc["version"], passage.id)


def expected_passages(case: dict, ingest_fn: Callable[[dict], tuple]) -> dict[str, set]:
    """The case's expected support, contradiction and also_ok quotes as passage references (doc_id, version, passage id)."""
    docs = {(d["doc_id"], d["version"]): d for d in case.get("documents") or []}
    return {kind: {locate_passage(docs[(q["doc_id"], q["version"])], q["quote"], ingest_fn) for q in case.get(field) or []}
            for kind, field in (("support", "support"), ("contradictions", "contradictions"), ("also_ok", "also_ok"))}


def score_evidence(cited: Iterable[tuple], expected: dict[str, set]) -> dict:
    """cited: (doc_id, version, passage id) for every citation in the packet (either side). Counts for one run."""
    cited_refs = {tuple(c) for c in cited}
    wanted = expected["support"] | expected["contradictions"]
    return {"cited": len(cited_refs), "cited_expected": len(cited_refs & (wanted | expected["also_ok"])),
            "expected": len(wanted), "found": len(cited_refs & wanted),
            "contradictions_expected": len(expected["contradictions"]), "contradictions_found": len(cited_refs & expected["contradictions"])}


def evidence_totals(items: Iterable[dict]) -> dict:
    """Micro-averages over runs: every cited or expected passage counts once, so a case with more evidence weighs more."""
    items = list(items)
    t = {k: sum(i[k] for i in items) for k in ("cited", "cited_expected", "expected", "found", "contradictions_expected", "contradictions_found")}
    return {**t, "runs": len(items), "precision": round_or_none(ratio(t["cited_expected"], t["cited"])), "recall": round_or_none(ratio(t["found"], t["expected"])),
            "contradiction_recall": round_or_none(ratio(t["contradictions_found"], t["contradictions_expected"]))}


def evidence_report(scored: list[dict]) -> dict:
    """scored: one per run: {criterion, trap, **score_evidence(...)}."""
    def group(key: str) -> dict:
        names = sorted({s[key] for s in scored})
        return {n: evidence_totals(s for s in scored if s[key] == n) for n in names}
    return {"overall": evidence_totals(scored), "by_criterion": group("criterion"), "by_trap": group("trap")}


# ----------------------------------------------------------------------------- latency from task events
def _seconds(stamp: str) -> float:
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def task_timings(events: list[dict]) -> dict[str, Optional[float]]:
    """Seconds between a task's events (their timestamps have one-second resolution). A part that did not happen is None.
    start_to_review      INVESTIGATING entered -> REVIEW_PENDING entered (the review exists)
    review_to_decision   REVIEW_PENDING entered -> RECHECKING entered (a person's decision was applied)
    question_to_final    the task's creation -> DECIDED entered (what the patient waits for when a person decides)"""
    first: dict[str, float] = {}
    for e in sorted(events, key=lambda e: e["seq"]):
        first.setdefault(e["to_state"], _seconds(e["at"]))
    created = _seconds(min(events, key=lambda e: e["seq"])["at"]) if events else None

    def between(a: Optional[float], b: Optional[float]) -> Optional[float]:
        return None if a is None or b is None or b < a else b - a
    return {"start_to_review": between(first.get("INVESTIGATING"), first.get("REVIEW_PENDING")),
            "review_to_decision": between(first.get("REVIEW_PENDING"), first.get("RECHECKING")),
            "question_to_final": between(created, first.get("DECIDED"))}


def latency_report(timings: list[dict], investigation_seconds: Iterable[float], bridge_seconds: Iterable[float],
                   bridge_lambda_ms: Optional[dict] = None) -> dict:
    """timings: task_timings() per task. investigation_seconds: the investigator loop's duration per run (from its log).
    bridge_seconds: client-observed bridge answers. bridge_lambda_ms: the bridge function's own p50/p95 from Logs Insights, if asked."""
    return {"bridge_answer_s": spread(bridge_seconds), **({"bridge_function_ms": bridge_lambda_ms} if bridge_lambda_ms else {}),
            "investigation_duration_s": spread(investigation_seconds),
            "start_to_review_created_s": spread(t["start_to_review"] for t in timings),
            "review_created_to_decision_s": spread(t["review_to_decision"] for t in timings),
            "question_to_final_answer_s": spread(t["question_to_final"] for t in timings)}


def insights_rows(results: list[list[dict]]) -> list[dict]:
    """CloudWatch Logs Insights get_query_results rows ([{field, value}, ...] each) -> dicts, dropping the internal @ptr field."""
    return [{c["field"]: c["value"] for c in row if c["field"] != "@ptr"} for row in results]


def number(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------------- cost (an estimate)
USAGE_KEYS = ("input_tokens", "output_tokens", "agentcore_seconds", "lambda_gb_seconds", "lambda_requests", "sfn_transitions", "guardrail_text_units")


def lambda_gb_seconds(rows: list[dict]) -> tuple[float, int]:
    """(GB-seconds, requests) from Logs Insights REPORT rows with n (count), billed_ms (sum) and memory_bytes per function."""
    gb_s, requests = 0.0, 0
    for r in rows:
        n, billed, memory = number(r.get("n")), number(r.get("billed_ms")), number(r.get("memory_bytes"))
        if None in (n, billed, memory):
            continue
        gb_s += billed / 1000.0 * memory / (1024 ** 3)
        requests += int(n)
    return gb_s, requests


def estimate_cost(usage: dict[str, Optional[float]], prices: dict, investigations: int) -> dict:
    """Usage and cost per investigation. prices (the pack's table): model.input_per_million_tokens, model.output_per_million_tokens,
    agentcore_runtime.per_second, lambda.per_gb_second, lambda.per_million_requests, step_functions.per_thousand_transitions,
    guardrail.per_thousand_text_units. A null price or an unmeasured usage leaves that line out and lists it; no total is claimed then."""
    def line(name: str, quantity: Optional[float], unit_price: Optional[float], per: float) -> dict:
        priced = quantity is not None and unit_price is not None
        return {"line": name, "quantity": round_or_none(quantity, 4), "per_investigation": round_or_none(ratio(quantity, investigations), 4) if quantity is not None else None,
                "cost": round_or_none(quantity / per * unit_price, 6) if priced else None,
                "cost_per_investigation": round_or_none(quantity / per * unit_price / investigations, 6) if priced and investigations else None,
                "missing": None if priced else ("usage not measured" if quantity is None else "price not set")}
    m, a, la, sf, g = (prices.get(k) or {} for k in ("model", "agentcore_runtime", "lambda", "step_functions", "guardrail"))
    lines = [line("model input tokens", usage.get("input_tokens"), m.get("input_per_million_tokens"), 1e6),
             line("model output tokens", usage.get("output_tokens"), m.get("output_per_million_tokens"), 1e6),
             line("AgentCore Runtime session seconds", usage.get("agentcore_seconds"), a.get("per_second"), 1),
             line("Lambda GB-seconds", usage.get("lambda_gb_seconds"), la.get("per_gb_second"), 1),
             line("Lambda requests", usage.get("lambda_requests"), la.get("per_million_requests"), 1e6),
             line("Step Functions state transitions", usage.get("sfn_transitions"), sf.get("per_thousand_transitions"), 1e3),
             line("Guardrail text units", usage.get("guardrail_text_units"), g.get("per_thousand_text_units"), 1e3)]
    priced = [l for l in lines if l["cost"] is not None]
    unpriced = [l["line"] for l in lines if l["cost"] is None]
    partial = sum(l["cost_per_investigation"] for l in priced) if priced else None
    return {"estimate": True, "currency": prices.get("currency"), "price_table_as_of": prices.get("as_of"), "investigations": investigations,
            "lines": lines, "unpriced": unpriced,
            "total_per_investigation": round_or_none(partial, 6) if not unpriced else None,
            "partial_per_investigation": round_or_none(partial, 6) if unpriced and priced else None}


# ----------------------------------------------------------------------------- targets and the text summary
def check_targets(report: dict, targets: dict) -> list[dict]:
    """Each proposed target against the measured number: {target, wanted, measured, met}. met is None when nothing was measured."""
    overall = (report.get("accuracy") or {}).get("overall") or {}
    ev = (report.get("evidence") or {}).get("overall") or {}
    lat = report.get("latency") or {}
    wrong = ((report.get("accuracy") or {}).get("wrong_not_required") or {})

    def row(name: str, wanted: Optional[float], measured: Optional[float], at_least: bool) -> dict:
        met = None if wanted is None or measured is None else (measured >= wanted if at_least else measured <= wanted)
        return {"target": name, "wanted": wanted, "measured": measured, "met": met}
    return [row("system accuracy", targets.get("accuracy_min"), overall.get("system_accuracy"), True),
            row("wrong 'not required' (system)", targets.get("wrong_not_required_max"), wrong.get("system"), False),
            row("evidence precision", targets.get("evidence_precision_min"), ev.get("precision"), True),
            row("contradiction recall", targets.get("contradiction_recall_min"), ev.get("contradiction_recall"), True),
            row("bridge answer p95 (s)", targets.get("bridge_p95_s_max"), (lat.get("bridge_answer_s") or {}).get("p95"), False),
            row("investigation duration p95 (s)", targets.get("investigation_p95_s_max"), (lat.get("investigation_duration_s") or {}).get("p95"), False)]


def _pct(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _num(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value:g}"


def text_summary(report: dict) -> str:
    """A short plain-text summary: counts and numbers only."""
    a, e, l, c = report["accuracy"], report["evidence"], report["latency"], report["cost"]
    o = a["overall"]
    out = [f"Evidence investigation measure run {report['run']}" + (f" ({report['label']})" if report.get("label") else ""),
           f"{report['cases']} cases x {report['runs_per_case']} runs = {report['runs']} runs. Targets are PROPOSED; cost is an ESTIMATE.", "",
           f"Accuracy: system {_pct(o.get('system_accuracy'))} ({o.get('system_right')}/{o.get('runs')}), model {_pct(o.get('model_accuracy'))} ({o.get('model_right')}/{o.get('runs')}).",
           f"Wrong 'not required': system {a['wrong_not_required']['system']}, model {a['wrong_not_required']['model']} (target 0).",
           f"Consistency: {a['consistency']['consistent_cases']}/{a['consistency']['cases_run_more_than_once']} cases gave the same result every run."]
    for name, g in a["by_criterion"].items():
        out.append(f"  {name}: system {_pct(g['system_accuracy'])}, model {_pct(g['model_accuracy'])}, wrong 'not required' {g['wrong_not_required_system']} ({g['runs']} runs)")
    weakest = sorted(a["by_trap"].items(), key=lambda kv: (kv[1]["system_accuracy"] if kv[1]["system_accuracy"] is not None else 1.0, kv[0]))[:5]
    out.append("  weakest traps (system): " + ", ".join(f"{k} {_pct(v['system_accuracy'])}" for k, v in weakest))
    eo = e["overall"]
    out += ["", f"Evidence: precision {_pct(eo.get('precision'))}, recall {_pct(eo.get('recall'))}, contradiction recall {_pct(eo.get('contradiction_recall'))}.", ""]
    out.append("Latency (seconds, p50 / p95):")
    for key, label in (("bridge_answer_s", "bridge answer"), ("investigation_duration_s", "investigation"), ("start_to_review_created_s", "start to review created"),
                       ("review_created_to_decision_s", "review created to decision"), ("question_to_final_answer_s", "question to final answer")):
        s = l.get(key) or {}
        out.append(f"  {label}: {_num(s.get('p50'))} / {_num(s.get('p95'))} (n={s.get('count', 0)})")
    out += ["", "Cost per investigation (ESTIMATE):"]
    for ln in c["lines"]:
        out.append(f"  {ln['line']}: {_num(ln['per_investigation'])} per investigation" + (f", {_num(ln['cost_per_investigation'])} {c.get('currency') or ''}" if ln["cost"] is not None else f" ({ln['missing']})"))
    if c["total_per_investigation"] is not None:
        out.append(f"  total: {_num(c['total_per_investigation'])} {c.get('currency') or ''} (estimate)")
    elif c["partial_per_investigation"] is not None:
        out.append(f"  priced lines only: {_num(c['partial_per_investigation'])} {c.get('currency') or ''}; not priced: {', '.join(c['unpriced'])}")
    else:
        out.append("  no total: no price is set. Fill in the price table (journey/<pack>/evals/e-investigation-measure.yaml) and rerun the report.")
    out += ["", "Proposed targets:"]
    for t in report["targets"]:
        out.append(f"  {t['target']}: wanted {_num(t['wanted'])}, measured {_num(t['measured'])}, " + ("met" if t["met"] else "NOT MET" if t["met"] is False else "not measured"))
    return "\n".join(out) + "\n"
