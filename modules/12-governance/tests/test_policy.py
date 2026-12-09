"""The data protection policy document (requirement 2.1)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from governance import policy

MODULE = Path(__file__).resolve().parents[1]


def test_both_statements_use_identical_identifiers():
    doc = policy.document("x", "/careconnect/demo/12-governance/data-protection-findings")
    audit, redact = doc["Statement"]
    assert audit["DataIdentifier"] == redact["DataIdentifier"]
    assert audit["Operation"]["Audit"]["FindingsDestination"]["CloudWatchLogs"]["LogGroup"].endswith("findings")
    assert redact["Operation"] == {"Deidentify": {"MaskConfig": {}}}
    assert doc["Version"] == "2021-06-01"


def test_without_findings_destination_masking_still_applies():
    doc = policy.document("x")
    assert doc["Statement"][0]["Operation"]["Audit"]["FindingsDestination"] == {}
    assert doc["Statement"][1]["Operation"]["Deidentify"] == {"MaskConfig": {}}


def test_identifiers_cover_health_and_identity():
    arns = policy.identifier_arns()
    ids = {a.rsplit("/", 1)[1] for a in arns}
    assert {"Name", "DateOfBirth", "Address", "PhoneNumber-US", "Ssn-US", "MedicareBeneficiaryNumber-US", "NationalProviderId-US"} <= ids
    assert all(a.startswith("arn:aws:dataprotection::aws:data-identifier/") for a in arns)
    assert len(ids) == len(arns)


def test_published_document_fits_a_standard_ssm_parameter():
    doc = policy.document("careconnect-abcdefghijklmnopqrst-data-protection", "/careconnect/abcdefghijklmnopqrst/12-governance/data-protection-findings")
    assert len(json.dumps(doc, separators=(",", ":"))) < 4096


def test_terraform_builds_the_same_statements():
    # infra/logs.tf must read the same identifier file and keep the same two operations.
    logs_tf = (MODULE / "infra" / "logs.tf").read_text()
    assert "data-protection-identifiers.json" in logs_tf
    assert re.search(r'Version\s*=\s*"2021-06-01"', logs_tf)
    assert "Audit" in logs_tf and "Deidentify" in logs_tf and "MaskConfig" in logs_tf
