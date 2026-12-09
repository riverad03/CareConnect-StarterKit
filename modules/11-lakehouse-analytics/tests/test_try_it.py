"""Unit tests for the module 11 driver (ingest.try_it), with fake S3, Athena and SSM. No network."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from careconnect_lib.contracts import errors

from ingest import try_it

NOW = datetime(2026, 11, 20, 18, 30, tzinfo=timezone.utc)
OUTPUTS = {"lake_bucket": "careconnect-try-11-lake", "athena_workgroup": "careconnect-try-11",
           "named_query_ids": json.dumps({"ava_containment": "q-1", "flow_outcomes": "q-2"})}
EXAMPLE_IDS = {"00000000-0000-4000-8000-000000000003", "00000000-0000-4000-8000-000000000004"}


class FakeSSM:
    def __init__(self, values):
        self.values = values

    def get_parameters_by_path(self, Path, Recursive=False, NextToken=None):  # noqa: N803 - boto3 names
        return {"Parameters": [{"Name": f"{Path}/{k}", "Value": v} for k, v in self.values.items()]}


class FakeS3:
    def __init__(self):
        self.puts = []

    def put_object(self, **kwargs):
        self.puts.append(kwargs)
        return {}


class FakeAthena:
    def __init__(self, states=("RUNNING", "SUCCEEDED"), rows=3):
        self.states = list(states)
        self.rows = rows
        self.started = []

    def get_named_query(self, NamedQueryId):  # noqa: N803
        return {"NamedQuery": {"QueryString": f"SELECT 1 -- {NamedQueryId}"}}

    def start_query_execution(self, **kwargs):
        self.started.append(kwargs)
        return {"QueryExecutionId": "exec-1"}

    def get_query_execution(self, QueryExecutionId):  # noqa: N803
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return {"QueryExecution": {"Status": {"State": state}}}

    def get_query_results(self, QueryExecutionId, NextToken=None):  # noqa: N803
        header = [{"Data": [{"VarCharValue": "day"}]}]
        body = [{"Data": [{"VarCharValue": "INTENT-VALUE-never-printed"}]} for _ in range(self.rows)]
        return {"ResultSet": {"Rows": header + body}}


class FakeSession:
    def __init__(self, values, athena=None):
        self.clients = {"ssm": FakeSSM(values), "s3": FakeS3(), "athena": athena or FakeAthena()}

    def client(self, name):
        return self.clients[name]


def args(**overrides):
    values = {"deployment": "try", "region": "test-region", "query": "ava_containment", "wait": 5}
    values.update(overrides)
    return argparse.Namespace(**values)


def test_writes_three_valid_rows_and_runs_the_query(capsys):
    session = FakeSession(OUTPUTS)
    lines = []
    assert try_it.run(args(), session=session, out=lines.append, now=NOW, sleep=lambda _: None) == 0

    puts = session.clients["s3"].puts
    schema = json.loads((try_it.SCHEMAS / "curated_conversation.schema.json").read_text())
    assert len(puts) == 3
    ids = set()
    for put in puts:
        row = json.loads(put["Body"])
        assert errors(schema, row) == []
        assert put["Bucket"] == OUTPUTS["lake_bucket"]
        assert put["Key"] == f"curated/dt={row['conversation_start'][:10]}/{row['conversation_id']}.json"
        assert row["conversation_start"].startswith("2026-11-20T18:")
        assert "ServerSideEncryption" not in put and "SSEKMSKeyId" not in put   # the bucket default applies
        ids.add(row["conversation_id"])
    assert len(ids) == 3 and not ids & EXAMPLE_IDS

    athena = session.clients["athena"]
    assert athena.started == [{"QueryString": "SELECT 1 -- q-1", "WorkGroup": OUTPUTS["athena_workgroup"]}]
    text = "\n".join(lines) + capsys.readouterr().out
    assert "wrote 3 rows to s3://careconnect-try-11-lake/curated/dt=2026-11-20/" in text
    assert "query ava_containment: SUCCEEDED, 3 result rows" in text
    # IDs and counts only: no row values, flow names or query results.
    for value in ("INTENT-VALUE", "Example Bot Flow", "nurse_line", "red_flag", "symptom_report"):
        assert value not in text


def test_failed_query_exits_1():
    lines = []
    session = FakeSession(OUTPUTS, athena=FakeAthena(states=("FAILED",)))
    assert try_it.run(args(), session=session, out=lines.append, now=NOW, sleep=lambda _: None) == 1
    assert lines[-1] == "query ava_containment: FAILED, 0 result rows"


def test_unknown_query_is_refused_before_writing():
    session = FakeSession(OUTPUTS)
    lines = []
    assert try_it.run(args(query="nope"), session=session, out=lines.append, now=NOW) == 1
    assert session.clients["s3"].puts == [] and "unknown query 'nope'" in lines[0]


def test_missing_outputs_exit_2():
    lines = []
    assert try_it.run(args(), session=FakeSession({"lake_bucket": "x"}), out=lines.append, now=NOW) == 2
    assert "module 11 isn't deployed for try" in lines[0] and "scripts/try.py 11-lakehouse-analytics" in lines[0]
