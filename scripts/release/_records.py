"""Eval-created records in module 08's table: which ones they are, and how to remove them.

The evals write records through module 08 when a scripted patient confirms a change:
draft MedicationRequests (renewals), Tasks (benefits cases), CommunicationRequests
(requests for a call), and the GUARD# items that block a duplicate pending change.
The selection here keeps everything else: loaded synthetic records (any ID in the
pack's bundles), an active or completed MedicationRequest, appointments, patients,
LOOKUP, LOOKUPREF and SESSION items.

Used by reset_eval_records.py and by messaging_evals.py (which removes the records
each run created). Works for any scenario pack.
"""

from __future__ import annotations

import json
from pathlib import Path

# Resource type -> fields an eval-created record must have (in its FHIR JSON).
EVAL_RECORD_TYPES: dict[str, dict[str, str]] = {"MedicationRequest": {"status": "draft"}, "Task": {}, "CommunicationRequest": {}}
GUARD_PREFIXES = ("GUARD#MedicationRequest#", "GUARD#Task#", "GUARD#CommunicationRequest#")


def _bundles(pack_dir: Path) -> list[list[dict]]:
    return [[e["resource"] for e in json.loads(p.read_text(encoding="utf-8")).get("entry", [])]
            for p in sorted((pack_dir / "data" / "fhir").glob("*.json"))]


def bundle_ids(pack_dir: Path) -> set[str]:
    """IDs of the loaded synthetic records of the types the evals create (never removed)."""
    return {r["id"] for resources in _bundles(pack_dir) for r in resources if r.get("resourceType") in EVAL_RECORD_TYPES}


def pack_patient_ids(pack_dir: Path) -> list[str]:
    """Every Patient ID in the pack's bundles, in file order (the index is how output names a patient)."""
    return [r["id"] for resources in _bundles(pack_dir) for r in resources if r.get("resourceType") == "Patient"]


def select(items: list[dict], loaded: set[str]) -> list[str]:
    """Sort keys of the eval-created items among one patient's DynamoDB items (pure)."""
    out = []
    for item in items:
        sk = item["sk"]["S"]
        if sk.startswith(GUARD_PREFIXES):
            out.append(sk)
            continue
        parts = sk.split("#", 2)
        if len(parts) != 3 or parts[0] != "RES" or parts[1] not in EVAL_RECORD_TYPES or parts[2] in loaded:
            continue
        wanted = EVAL_RECORD_TYPES[parts[1]]
        if wanted:
            try:
                resource = json.loads(item.get("resource_json", {}).get("S", "{}"))
            except ValueError:
                continue
            if any(resource.get(k) != v for k, v in wanted.items()):
                continue
        out.append(sk)
    return out


def kind_of(sk: str) -> str:
    """'RES#Task', 'GUARD#CommunicationRequest', ... (for counts)."""
    return "#".join(sk.split("#")[:2])


def _read_function_env(session, deployment: str) -> tuple[dict, dict]:
    """Module 08's published outputs and its read function's environment variables."""
    from _judge import ssm_outputs  # noqa: PLC0415

    m08 = ssm_outputs(session, deployment, "08-ehr-data")
    if not m08.get("read_function_name"):
        raise SystemExit("module 08 (08-ehr-data) isn't deployed for this deployment")
    config = session.client("lambda").get_function_configuration(FunctionName=m08["read_function_name"])
    return m08, config.get("Environment", {}).get("Variables", {})


def backend_of(env: dict, m08: dict) -> str:
    """Module 08's EHR backend: the read function's EHR_BACKEND, else its ehr_backend output, else 'unknown'."""
    return env.get("EHR_BACKEND") or m08.get("ehr_backend") or "unknown"


def ehr_table(session, deployment: str) -> str:
    """Module 08's table name, from its read function's environment (as messaging_evals does)."""
    return _read_function_env(session, deployment)[1]["EHR_TABLE"]


def ehr_backend(session, deployment: str) -> str:
    """dynamodb, healthlake, external_fhir or 'unknown'. Only dynamodb keeps clinical records in the table."""
    m08, env = _read_function_env(session, deployment)
    return backend_of(env, m08)


def refusal(backend: str) -> str:
    """Why eval records can't be removed on this backend (one line, no data)."""
    return (f"module 08 uses the {backend} backend; this reset only covers dynamodb, so FHIR records "
            "would stay; nothing deleted")


def query_patient(ddb, table: str, patient_id: str) -> list[dict]:
    """All of one patient's items (every page)."""
    items, kwargs = [], {}
    while True:
        r = ddb.query(TableName=table, KeyConditionExpression="pk = :p",
                      ExpressionAttributeValues={":p": {"S": f"PATIENT#{patient_id}"}}, **kwargs)
        items += r.get("Items", [])
        if "LastEvaluatedKey" not in r:
            return items
        kwargs = {"ExclusiveStartKey": r["LastEvaluatedKey"]}


def eval_keys(ddb, table: str, patient_id: str, loaded: set[str]) -> set[tuple[str, str]]:
    """(pk, sk) of one patient's eval-created items."""
    return {(f"PATIENT#{patient_id}", sk) for sk in select(query_patient(ddb, table, patient_id), loaded)}


def delete(ddb, table: str, keys: list[tuple[str, str]]) -> int:
    """Delete the (pk, sk) items; returns how many were deleted (one already gone isn't counted)."""
    done = 0
    for pk, sk in keys:
        try:
            ddb.delete_item(TableName=table, Key={"pk": {"S": pk}, "sk": {"S": sk}}, ConditionExpression="attribute_exists(pk)")
        except ddb.exceptions.ConditionalCheckFailedException:
            continue
        done += 1
    return done
