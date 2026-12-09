"""Tests for scripts/check_layout.py (00-module-contract Requirement 2)."""

from __future__ import annotations

import check_layout
from conftest import valid_manifest

BASE = {"README.md": "x", "architecture.mmd": "flowchart LR\n", "infra/main.tf": "", "tests/requirements.txt": "pytest\n"}


def test_minimal_module_passes(tmp_path, make_module):
    make_module(manifest=valid_manifest(), files=BASE)
    assert check_layout.check(tmp_path / "modules") == []


def test_missing_required_items(tmp_path, make_module):
    make_module(manifest=valid_manifest(), files={"README.md": "x"})
    findings = "\n".join(check_layout.check(tmp_path / "modules"))
    for item in ("architecture.mmd", "infra/", "tests/"):
        assert f"missing {item}" in findings


def test_tests_need_requirements(tmp_path, make_module):
    files = {k: v for k, v in BASE.items() if k != "tests/requirements.txt"} | {"tests/test_x.py": ""}
    make_module(manifest=valid_manifest(), files=files)
    assert any("requirements.txt" in f for f in check_layout.check(tmp_path / "modules"))


def test_optional_folders_allowed_and_unknown_rejected(tmp_path, make_module):
    make_module(manifest=valid_manifest(), files=BASE | {"flows/a.tftpl": "", "web/p.html": "", "notes/todo.md": ""})
    findings = check_layout.check(tmp_path / "modules")
    assert len(findings) == 1 and "'notes'" in findings[0]


def test_lib_must_match_helpers(tmp_path, make_module):
    make_module(manifest=valid_manifest(helpers=["logs"]), files=BASE)
    assert any("lib/ is missing" in f for f in check_layout.check(tmp_path / "modules"))
    make_module(name="01-front-door", manifest=valid_manifest(id="01", name="front-door"),
                files=BASE | {"lib/careconnect_lib/__init__.py": ""})
    assert any("lists no helpers" in f for f in check_layout.check(tmp_path / "modules"))


def test_generated_entries_ignored(tmp_path, make_module):
    make_module(manifest=valid_manifest(), files=BASE | {".pytest_cache/x": "", "__pycache__/y": ""})
    assert check_layout.check(tmp_path / "modules") == []
