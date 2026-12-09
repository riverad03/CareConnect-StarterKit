"""Every module's fallback data protection policy masks exactly module 12's identifiers."""

from __future__ import annotations

import json
import re

from _common import MODULES_DIR

CANONICAL = MODULES_DIR / "12-governance" / "policy" / "data-protection-identifiers.json"
PREFIX = "arn:aws:dataprotection::aws:data-identifier/"


def fallbacks():
    return sorted(MODULES_DIR.glob("*/infra/data-protection-policy.json.tftpl"))


def test_at_least_module_08_has_a_fallback():
    assert any("08-ehr-data" in str(p) for p in fallbacks())


def test_fallbacks_match_canonical_identifiers():
    expected = [PREFIX + i for i in json.loads(CANONICAL.read_text())["identifiers"]]
    for path in fallbacks():
        doc = json.loads(re.sub(r"\$\{[a-z_]+\}", "x", path.read_text()))
        audit, redact = doc["Statement"]
        assert audit["DataIdentifier"] == expected, path
        assert redact["DataIdentifier"] == expected, path
        assert redact["Operation"] == {"Deidentify": {"MaskConfig": {}}}, path


def test_every_module_with_log_groups_attaches_the_policy():
    for infra in sorted(MODULES_DIR.glob("*/infra")):
        text = " ".join(p.read_text() for p in infra.glob("*.tf"))
        if 'resource "aws_cloudwatch_log_group"' in text:
            assert "aws_cloudwatch_log_data_protection_policy" in text, infra


def test_every_log_group_has_a_policy():
    """Each log group is referenced from a file that declares a data protection policy."""
    missing = []
    for infra in sorted(MODULES_DIR.glob("*/infra")):
        files = [p.read_text() for p in infra.glob("*.tf")]
        groups = {n for text in files for n in re.findall(r'resource "aws_cloudwatch_log_group" "([\w-]+)"', text)}
        protected = " ".join(t for t in files if 'resource "aws_cloudwatch_log_data_protection_policy"' in t)
        missing += [
            f"{infra.parent.name}: {name}" for name in sorted(groups)
            if not re.search(rf"aws_cloudwatch_log_group\.{re.escape(name)}\b", protected)
        ]
    assert not missing, missing
