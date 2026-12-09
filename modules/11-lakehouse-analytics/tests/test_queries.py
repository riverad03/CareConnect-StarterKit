"""The ready-made queries read only curated columns, so they work on either source (Requirement 3.2)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1]
QUERIES = sorted((MODULE / "infra" / "queries").glob("*.sql"))
SCHEMA = json.loads((MODULE / "schemas" / "curated_conversation.schema.json").read_text())
COLUMNS = set(SCHEMA["properties"]) | {"dt"}
FLOW_FIELDS = set(SCHEMA["properties"]["flows"]["items"]["properties"])
# SQL words, functions and aliases the queries use, which aren't columns.
SQL = {"select", "as", "from", "where", "and", "or", "not", "group", "by", "order", "desc", "asc", "count", "count_if",
       "coalesce", "round", "avg", "date_format", "current_date", "interval", "day", "true", "false", "cross", "join",
       "unnest", "distinct", "t", "f", "null", "is", "sum"}
ALIASES = {"intent", "conversations", "contained", "handed_off", "containment_pct",
           "reason", "route", "reached_an_agent", "avg_queue_seconds", "flow", "flow_type", "exit_reason",
           "transfer_type", "times"}


def render(path: Path) -> str:
    return path.read_text().replace("${database}", "careconnect_test_11").replace("${table}", "conversations")


def identifiers(sql: str) -> set[str]:
    body = re.sub(r"--.*", "", sql)
    body = re.sub(r"'[^']*'", "", body)          # string literals
    body = re.sub(r'"[^"]*"', "", body)          # quoted database and table
    return {w.lower() for w in re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", body)}


def test_the_three_queries_exist():
    assert [q.stem for q in QUERIES] == ["ava_containment", "escalation_reasons", "flow_outcomes"]


@pytest.mark.parametrize("path", QUERIES, ids=lambda p: p.stem)
def test_queries_use_only_curated_columns(path):
    sql = render(path)
    unknown = identifiers(sql) - COLUMNS - SQL - ALIASES - FLOW_FIELDS - {"name", "type"}
    assert not unknown, f"{path.name} uses names that aren't curated columns: {sorted(unknown)}"
    for field in re.findall(r"\bf\.([a-z_]+)", sql):
        assert field in FLOW_FIELDS


@pytest.mark.parametrize("path", QUERIES, ids=lambda p: p.stem)
def test_queries_are_bounded_and_explicit(path):
    sql = render(path)
    assert "SELECT *" not in sql.upper()
    assert "dt >=" in sql                         # partition filter: scans a week, not the whole lake
    assert '"careconnect_test_11"."conversations"' in sql
    assert "${" not in sql
