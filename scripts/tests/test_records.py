"""Eval-record selection and the reset command (scripts/release/_records.py, reset_eval_records.py). moto, no AWS."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release"))
import _records  # noqa: E402
import reset_eval_records  # noqa: E402
from _common import EXIT_FINDINGS, EXIT_OK, EXIT_USAGE, REPO_ROOT  # noqa: E402

REGION = "us-east-1"
TABLE = "careconnect-test-08-ehr"


def item(sk: str, resource: dict | None = None, pk: str = "PATIENT#p1") -> dict:
    out = {"pk": {"S": pk}, "sk": {"S": sk}}
    if resource is not None:
        out["resource_json"] = {"S": json.dumps(resource)}
    return out


def test_select_keeps_everything_but_eval_records():
    items = [
        item("RES#MedicationRequest#new-draft", {"status": "draft"}),
        item("RES#MedicationRequest#new-active", {"status": "active"}),
        item("RES#MedicationRequest#loaded-draft", {"status": "draft"}),
        item("RES#Task#loaded-task", {"status": "requested"}),
        item("RES#Task#new-task", {"status": "requested"}),
        item("RES#CommunicationRequest#new-cr", {"status": "active"}),
        item("RES#Appointment#new-appt", {"status": "booked"}),
        item("RES#Patient#p1", {}),
        item("RES#DiagnosticReport#dr1", {"status": "final"}),
        item("GUARD#MedicationRequest#orig"),
        item("GUARD#Task#check-1"),
        item("GUARD#CommunicationRequest#topic_a"),
        item("GUARD#Appointment#slot"),
        item("LOOKUPREF"),
        item("SESSION"),
    ]
    got = _records.select(items, {"loaded-draft", "loaded-task"})
    assert got == ["RES#MedicationRequest#new-draft", "RES#Task#new-task", "RES#CommunicationRequest#new-cr",
                   "GUARD#MedicationRequest#orig", "GUARD#Task#check-1", "GUARD#CommunicationRequest#topic_a"]


@pytest.mark.parametrize("pack", ["careconnect-health", "careconnect-labs"])
def test_pack_ids(pack):
    pack_dir = REPO_ROOT / "journey" / pack
    patients = _records.pack_patient_ids(pack_dir)
    assert len(patients) == 20 and len(set(patients)) == 20
    assert _records.bundle_ids(pack_dir)          # the loaded MedicationRequests are kept


@pytest.fixture
def table(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    with mock_aws():
        ddb = boto3.client("dynamodb", region_name=REGION)
        ddb.create_table(TableName=TABLE, BillingMode="PAY_PER_REQUEST",
                         KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
                         AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"},
                                               {"AttributeName": "sk", "AttributeType": "S"}])
        monkeypatch.setattr(_records, "ehr_table", lambda session, deployment: TABLE)
        monkeypatch.setattr(_records, "ehr_backend", lambda session, deployment: "dynamodb")
        pack = REPO_ROOT / "journey" / "careconnect-labs"
        pid = _records.pack_patient_ids(pack)[3]
        loaded = sorted(_records.bundle_ids(pack))[0]
        pk = f"PATIENT#{pid}"
        for it in (item("RES#CommunicationRequest#cr-1", {"status": "active"}, pk),
                   item("GUARD#CommunicationRequest#topic_a", None, pk),
                   item(f"RES#MedicationRequest#{loaded}", {"status": "draft"}, pk),
                   item("RES#Appointment#a-1", {"status": "booked"}, pk)):
            ddb.put_item(TableName=TABLE, Item=it)
        yield ddb, pk


def run(*extra: str) -> int:
    return reset_eval_records.main(["--deployment", "test", "--region", REGION, "--pack", "careconnect-labs", *extra])


def sks(ddb, pk):
    return {i["sk"]["S"] for i in ddb.query(TableName=TABLE, KeyConditionExpression="pk = :p",
                                            ExpressionAttributeValues={":p": {"S": pk}})["Items"]}


def test_dry_run_lists_ids_only_and_deletes_nothing(table, capsys):
    ddb, pk = table
    assert run() == EXIT_OK
    out = capsys.readouterr().out
    assert "patient[3] RES#CommunicationRequest#cr-1" in out and "patient[3] GUARD#CommunicationRequest#topic_a" in out
    assert "selected 2 items under 1 patients" in out and "nothing deleted" in out
    assert len(sks(ddb, pk)) == 4
    names = set()
    for f in (REPO_ROOT / "journey" / "careconnect-labs" / "data" / "fhir").glob("*.json"):
        for e in json.loads(f.read_text())["entry"]:
            if e["resource"]["resourceType"] == "Patient":
                names |= {n["family"] for n in e["resource"]["name"]} | {g for n in e["resource"]["name"] for g in n.get("given", [])}
                names.add(e["resource"]["id"])
    assert not any(n in out for n in names)


def test_apply_refuses_on_a_count_mismatch(table, capsys):
    ddb, pk = table
    assert run("--apply", "--expect", "3") == EXIT_FINDINGS
    assert "refusing: selected 2, expected 3" in capsys.readouterr().out
    assert len(sks(ddb, pk)) == 4


def test_apply_needs_expect(table):
    assert run("--apply") == EXIT_USAGE


def test_apply_deletes_only_eval_records(table, capsys):
    ddb, pk = table
    assert run("--apply", "--expect", "2") == EXIT_OK
    assert "deleted 2 items" in capsys.readouterr().out
    left = sks(ddb, pk)
    assert left == {s for s in left if s.startswith(("RES#MedicationRequest#", "RES#Appointment#"))} and len(left) == 2


# --------------------------------------------------------------------------- FHIR backends (R2)

@pytest.mark.parametrize("backend", ["healthlake", "external_fhir"])
@pytest.mark.parametrize("extra", [(), ("--apply", "--expect", "2")])
def test_reset_refuses_on_fhir_backends(table, monkeypatch, capsys, backend, extra):
    ddb, pk = table
    monkeypatch.setattr(_records, "ehr_backend", lambda session, deployment: backend)
    assert run(*extra) == EXIT_FINDINGS
    out = capsys.readouterr().out
    assert f"module 08 uses the {backend} backend" in out and "nothing deleted" in out
    assert "patient[" not in out
    assert len(sks(ddb, pk)) == 4


class _Lambda:
    def __init__(self, env):
        self.env = env

    def get_function_configuration(self, FunctionName):  # noqa: N803 - boto3 argument name
        return {"Environment": {"Variables": self.env}}


class _Session:
    def __init__(self, env):
        self.env = env

    def client(self, name):
        assert name == "lambda"
        return _Lambda(self.env)


@pytest.mark.parametrize("env, outputs, expected", [
    ({"EHR_BACKEND": "healthlake", "EHR_TABLE": TABLE}, {"ehr_backend": "dynamodb"}, "healthlake"),
    ({"EHR_TABLE": TABLE}, {"ehr_backend": "external_fhir"}, "external_fhir"),
    ({"EHR_TABLE": TABLE}, {}, "unknown"),
])
def test_ehr_backend_reads_the_function_then_the_output(monkeypatch, env, outputs, expected):
    import _judge
    monkeypatch.setattr(_judge, "ssm_outputs", lambda session, d, m: {"read_function_name": "f", **outputs})
    assert _records.ehr_backend(_Session(env), "test") == expected
    assert _records.ehr_table(_Session(env), "test") == TABLE
