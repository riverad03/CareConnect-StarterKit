"""Tests for sync_helpers.py, check_isolation.py and copy_out.py (Requirement 4)."""

from __future__ import annotations

import shutil

import pytest

import check_isolation
import copy_out
import sync_helpers
from conftest import valid_manifest


@pytest.fixture
def shared(tmp_path):
    d = tmp_path / "shared" / "python" / "careconnect_lib"
    d.mkdir(parents=True)
    (d / "logs.py").write_text("def info(event):\n    return event\n", encoding="utf-8")
    (d / "config.py").write_text("def get(name):\n    return name\n", encoding="utf-8")
    (d / "needs_logs.py").write_text("from careconnect_lib import logs\n", encoding="utf-8")
    return d


# ------------------------------------------------------------------ sync (4.1-4.3)

def test_sync_writes_listed_helpers_with_header(tmp_path, make_module, shared):  # 4.1, 4.2
    module = make_module(manifest=valid_manifest(helpers=["logs"]))
    assert sync_helpers.sync(tmp_path / "modules", shared) == []
    vendored = (module / "lib" / "careconnect_lib" / "logs.py").read_text()
    assert vendored.startswith("# GENERATED from shared/python/careconnect_lib/logs.py")
    assert "def info" in vendored
    assert (module / "lib" / "careconnect_lib" / "__init__.py").exists()
    assert not (module / "lib" / "careconnect_lib" / "config.py").exists()


def test_check_passes_after_sync(tmp_path, make_module, shared):  # 4.3
    make_module(manifest=valid_manifest(helpers=["logs", "config"]))
    sync_helpers.sync(tmp_path / "modules", shared)
    assert sync_helpers.sync(tmp_path / "modules", shared, check_only=True) == []


def test_check_detects_hand_edit(tmp_path, make_module, shared):  # 4.3
    module = make_module(manifest=valid_manifest(helpers=["logs"]))
    sync_helpers.sync(tmp_path / "modules", shared)
    (module / "lib" / "careconnect_lib" / "logs.py").write_text("edited\n")
    findings = sync_helpers.sync(tmp_path / "modules", shared, check_only=True)
    assert any("differs from shared/" in f for f in findings)


def test_check_detects_missing_and_stale(tmp_path, make_module, shared):  # 4.1, 4.3
    module = make_module(manifest=valid_manifest(helpers=["logs"]))
    stale = module / "lib" / "careconnect_lib" / "config.py"
    stale.parent.mkdir(parents=True)
    stale.write_text("old\n")
    findings = sync_helpers.sync(tmp_path / "modules", shared, check_only=True)
    assert any("logs.py: missing" in f for f in findings)
    assert any("config.py: not listed" in f for f in findings)
    sync_helpers.sync(tmp_path / "modules", shared)
    assert not stale.exists()


def test_helper_dependency_must_be_listed(tmp_path, make_module, shared):
    make_module(manifest=valid_manifest(helpers=["needs_logs"]))
    findings = sync_helpers.sync(tmp_path / "modules", shared, check_only=True)
    assert any("imports 'logs'" in f for f in findings)


# ------------------------------------------------------------------ isolation (4.4)

@pytest.mark.parametrize(
    "rel_path, content, expected",
    [
        ("src/a.py", "import shared.python.careconnect_lib\n", "imports 'shared.python.careconnect_lib'"),
        ("src/a.py", "from shared.python import x\n", "imports 'shared.python'"),
        ("src/a.py", "from scripts import _common\n", "imports 'scripts'"),
        ("src/a.py", "from ... import other_module\n", "climbs above the module folder"),
        ("src/a.py", "import sys\nsys.path.insert(0, '../../shared')\n", "edits sys.path"),
        ("app/src/x.ts", "import { a } from '../../../shared/thing';\n", "imports '../../../shared/thing'"),
        ("app/src/x.js", "const a = require('../../../../scripts/x');\n", "imports '../../../../scripts/x'"),
        ("infra/main.tf", 'module "x" {\n  source = "../../01-front-door/infra"\n}\n', "is outside the module"),
    ],
)
def test_isolation_violations(tmp_path, make_module, rel_path, content, expected):
    make_module(manifest=valid_manifest(), files={rel_path: content})
    findings = check_isolation.check(tmp_path / "modules")
    assert any(expected in f for f in findings), findings


def test_isolation_allows_local_imports(tmp_path, make_module):
    make_module(
        manifest=valid_manifest(),
        files={
            "src/handler.py": "from careconnect_lib import logs\nfrom . import helpers\nimport boto3\n",
            "src/helpers.py": "",
            "src/__init__.py": "",
            "app/src/x.ts": "import { a } from './local';\nimport React from 'react';\n",
            "infra/main.tf": 'module "kms" {\n  source = "./kms"\n}\nmodule "reg" {\n  source = "terraform-aws-modules/s3-bucket/aws"\n}\n',
        },
    )
    assert check_isolation.check(tmp_path / "modules") == []


# ------------------------------------------------------------------ copy-out (4.5)

uv_missing = shutil.which("uv") is None


@pytest.mark.skipif(uv_missing, reason="uv not installed")
def test_copy_out_passes_for_self_contained_module(make_module):
    module = make_module(
        manifest=valid_manifest(),
        files={
            "pytest.ini": "[pytest]\npythonpath = src lib\n",
            "lib/careconnect_lib/__init__.py": "",
            "lib/careconnect_lib/logs.py": "def ok():\n    return True\n",
            "src/handler.py": "from careconnect_lib import logs\n\ndef handle():\n    return logs.ok()\n",
            "tests/requirements.txt": "pytest==9.1.1\n",
            "tests/test_handler.py": "import handler\n\ndef test_handle():\n    assert handler.handle()\n",
        },
    )
    passed, output = copy_out.run_copy_out(module)
    assert passed, output


@pytest.mark.skipif(uv_missing, reason="uv not installed")
def test_copy_out_fails_when_module_depends_on_repo(make_module):
    module = make_module(
        manifest=valid_manifest(),
        files={
            "pytest.ini": "[pytest]\npythonpath = src ../../shared/python\n",
            "src/handler.py": "from careconnect_lib import logs\n",
            "tests/requirements.txt": "pytest==9.1.1\n",
            "tests/test_handler.py": "import handler\n\ndef test_import():\n    assert handler\n",
        },
    )
    # Even with a path that works inside the repo layout, the copy has no shared/.
    passed, _ = copy_out.run_copy_out(module)
    assert not passed


def test_copy_out_requires_tests_requirements(make_module):
    module = make_module(manifest=valid_manifest(), files={"tests/test_x.py": ""})
    passed, output = copy_out.run_copy_out(module)
    assert not passed
    assert "requirements.txt is missing" in output
