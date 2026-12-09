"""Tests for the custom Checkov policy in scripts/checkov/ (eval E13: no wildcard IAM actions)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from _common import REPO_ROOT

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "checkov"


def run_checkov(directory: Path) -> dict:
    result = subprocess.run(
        [
            sys.executable, "-m", "checkov.main", "-d", str(directory), "--framework", "terraform",
            "--external-checks-dir", str(REPO_ROOT / "scripts" / "checkov"),
            "--check", "CKV_CC_1,CKV_CC_2", "--output", "json", "--quiet",
        ],
        capture_output=True, text=True, check=False,
    )
    return json.loads(result.stdout)


def failed_ids(report: dict) -> set[str]:
    return {c["check_id"] for c in report.get("results", {}).get("failed_checks", [])}


def test_wildcards_fail():
    assert failed_ids(run_checkov(FIXTURES / "bad")) == {"CKV_CC_1", "CKV_CC_2"}


def test_scoped_actions_pass():
    report = run_checkov(FIXTURES / "good")
    assert failed_ids(report) == set()
    assert report["summary"]["passed"] == 2
