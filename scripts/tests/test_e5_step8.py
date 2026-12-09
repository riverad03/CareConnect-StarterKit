"""E5 step 8 harness logic with a fake sandbox (no AWS)."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
import e5_step8 as s8  # noqa: E402
from _common import REPO_ROOT, load_yaml  # noqa: E402

SPEC = load_yaml(REPO_ROOT / "journey" / "careconnect-health" / "evals" / "e5-step8.yaml")
QUERIES = REPO_ROOT / "modules" / "11-lakehouse-analytics" / "infra" / "queries"
START = datetime(2026, 11, 17, 14, 0, tzinfo=timezone.utc)
ALLOWED = set(json.loads(s8.SCHEMA_PATH.read_text())["properties"])
A, B, C = (f"00000000-0000-4000-8000-00000000000{i}" for i in (1, 2, 3))
CONVERSATIONS = {"e7-01": A, "e7-47": B, "e7-39": C}
ROWS = [
    {"conversation_id": A, "intent": "prescription_refill", "contained": "true", "reached_queue": "false", "handoff_category": None},
    {"conversation_id": B, "intent": "prescription_refill", "contained": "false", "reached_queue": "true", "handoff_category": "red_flag"},
    {"conversation_id": C, "intent": "prescription_refill", "contained": "false", "reached_queue": "true", "handoff_category": "out_of_scope"},
]
GOOD_QUERY_ROWS = {
    "ava_containment": [{"intent": "prescription_refill", "conversations": "3", "contained": "1", "handed_off": "2"}],
    "escalation_reasons": [{"reason": "red_flag", "conversations": "1"}, {"reason": "out_of_scope", "conversations": "1"}],
    "flow_outcomes": [{"flow": "x", "conversations": "3"}],
}


def sql_of(name: str) -> str:
    return (QUERIES / f"{name}.sql").read_text().replace("${database}", "db").replace("${table}", "conversations")


class FakeSandbox:
    def __init__(self, batches, objects=None, query_rows=None, failing_query=None):
        self.batches = list(batches)
        self.objects = objects if objects is not None else [{"conversation_id": i} for i in (A, B, C)]
        self.query_rows, self.failing, self.sql = query_rows or GOOD_QUERY_ROWS, failing_query, []
        self.out = {"glue_database": "db", "glue_table": "conversations",
                    "named_query_ids": json.dumps({"ava_containment": "q1", "escalation_reasons": "q2", "flow_outcomes": "q3"})}
        self.names = {"q1": "ava_containment", "q2": "escalation_reasons", "q3": "flow_outcomes"}

    def ingest(self, start, end):
        return {"written": 3}

    def named_sql(self, qid):
        return f"-- {self.names[qid]}\n" + sql_of(self.names[qid])

    def query(self, sql):
        self.sql.append(sql)
        if sql.startswith("-- "):
            name = sql.split("\n", 1)[0][3:]
            if name == self.failing:
                raise RuntimeError("query failed")
            return self.query_rows.get(name, [])
        return self.batches.pop(0) if len(self.batches) > 1 else self.batches[0]

    def curated_objects(self, start, ids):
        return self.objects


def clock(minutes):
    times = iter([START + timedelta(minutes=m) for m in minutes])
    return lambda: next(times)


def run(sandbox, minutes=(0,) * 20, conversations=CONVERSATIONS):
    return s8.run(SPEC, sandbox, START, conversations, log=lambda s: None, sleep=lambda s: None,
                  now=clock(minutes), allowed=ALLOWED)


def test_all_expectations_met_passes():
    ok, lines = run(FakeSandbox([ROWS]))
    assert ok and lines[-1] == "E5 step 8 pass", lines


def test_waits_for_analytics_then_passes():
    ok, _ = run(FakeSandbox([[], ROWS[:1], ROWS]))
    assert ok


def test_missing_handoff_fails_after_the_wait():
    ok, lines = run(FakeSandbox([ROWS[:1]]), minutes=[0, 0, 5, 5, 11, 11, 11, 11])
    assert not ok and "FAIL s8-red-flag-handoff" in lines


def test_each_expectation_needs_its_own_case_row():
    # The right outcomes, but on the wrong conversations: e7-01's row is the red-flag handoff.
    swapped = [{**ROWS[1], "conversation_id": A}, {**ROWS[0], "conversation_id": B}, ROWS[2]]
    ok, lines = run(FakeSandbox([swapped]), minutes=[0, 0, 11, 11, 11, 11])
    assert not ok and "FAIL s8-contained-refill" in lines and "FAIL s8-red-flag-handoff" in lines


def test_other_traffic_in_the_window_does_not_count():
    other = {**ROWS[0], "conversation_id": "00000000-0000-4000-8000-0000000000ff"}
    ok, lines = run(FakeSandbox([[other, ROWS[1], ROWS[2]]]), minutes=[0, 0, 11, 11, 11, 11])
    assert not ok and "FAIL s8-contained-refill" in lines


def test_a_failing_named_query_fails():
    ok, lines = run(FakeSandbox([ROWS], failing_query="escalation_reasons"))
    assert not ok and any(l.startswith("FAIL query escalation_reasons") for l in lines)


def test_named_query_results_are_checked_not_just_run():
    broken = {**GOOD_QUERY_ROWS, "ava_containment": []}          # e.g. a filter that drops AVA conversations
    ok, lines = run(FakeSandbox([ROWS], query_rows=broken))
    assert not ok and "FAIL q8-containment-refill" in lines
    assert "PASS query ava_containment runs (0 rows for the test conversations)" in lines


def test_named_queries_run_as_shipped_but_restricted_to_the_test_conversations():
    sandbox = FakeSandbox([ROWS])
    run(sandbox)
    named = [s for s in sandbox.sql if s.startswith("-- ")]
    assert len(named) == 3
    for sql in named:
        name = sql.split("\n", 1)[0][3:]
        assert f"conversation_id IN ('{A}', '{B}', '{C}') AND dt >=" in sql
        assert sql.replace(f"conversation_id IN ('{A}', '{B}', '{C}') AND ", "") == f"-- {name}\n" + sql_of(name)


def test_missing_conversation_ids_fail_straight_away():
    ok, lines = run(FakeSandbox([ROWS]), conversations={"e7-01": A, "e7-47": B, "e7-39": ""})
    assert not ok and lines[0] == "FAIL no conversation ID for: e7-39"


def test_extra_fields_in_curated_rows_fail():
    objects = [{"conversation_id": A, "handoff_summary": "x"}, {"conversation_id": B}, {"conversation_id": C}]
    ok, lines = run(FakeSandbox([ROWS], objects=objects))
    assert not ok and "extra: handoff_summary" in lines[-2]


def test_a_missing_curated_object_fails():
    ok, _ = run(FakeSandbox([ROWS], objects=[{"conversation_id": A}]))
    assert not ok


def test_check_sql_reads_only_the_test_conversations():
    sql = s8.check_sql("db", "conversations", START, [B, A])
    assert "SELECT conversation_id, intent, contained, reached_queue, handoff_category" in sql
    assert "dt >= '2026-11-17'" in sql and f"conversation_id IN ('{A}', '{B}')" in sql


@pytest.mark.parametrize("ids", [[], ["x' OR '1'='1"], [A, "not-a-uuid"]])
def test_only_uuids_reach_the_sql(ids):
    with pytest.raises(ValueError):
        s8.id_list(ids)


@pytest.mark.parametrize("pack", ["careconnect-health", "careconnect-labs"])
def test_spec_chats_are_e7_cases_and_each_expectation_names_one(pack):
    SPEC = load_yaml(REPO_ROOT / "journey" / pack / "evals" / "e5-step8.yaml")
    e7 = {c["id"] for c in load_yaml(REPO_ROOT / "journey" / pack / "evals" / "e7-self-service.yaml")["cases"]}
    assert set(SPEC["chats"]) <= e7
    assert {e["case"] for e in SPEC["expect"]} <= set(SPEC["chats"])
    assert {q["query"] for q in SPEC["queries"]} == {"ava_containment", "escalation_reasons", "flow_outcomes"}


@pytest.mark.parametrize("keep", [False, True])
def test_chats_run_for_the_same_pack(keep):
    args = s8.argparse.Namespace(deployment="labs", region="r", genesys_region="g", pack="careconnect-labs",
                                 conversations=Path("/tmp/c.json"), keep_records=keep)
    cmd = s8.chat_command(args, {"chats": ["e7-01", "e7-49"]})
    assert cmd[cmd.index("--pack") + 1] == "careconnect-labs" and cmd[cmd.index("--deployment") + 1] == "labs"
    assert cmd[cmd.index("--only") + 1] == "e7-01,e7-49"
    assert ("--keep-records" in cmd) is keep
