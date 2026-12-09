"""Test setup for repo tooling: make scripts/ importable and provide fixture builders."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS_DIR))


@pytest.fixture
def make_module(tmp_path):
    """Create a minimal module folder under tmp_path/modules and return its path."""

    def _make(name: str = "08-ehr-data", manifest: dict | None = None, files: dict[str, str] | None = None) -> Path:
        module_dir = tmp_path / "modules" / name
        module_dir.mkdir(parents=True, exist_ok=True)
        if manifest is not None:
            (module_dir / "module.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
        for rel_path, content in (files or {}).items():
            target = module_dir / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return module_dir

    return _make


def valid_manifest(**overrides) -> dict:
    manifest = {
        "id": "08",
        "name": "ehr-data",
        "title": "Backend / EHR data",
        "steps": [1, 2],
        "slice": 1,
        "depends_on": [],
        "outputs": [],
        "genesys_features": ["data_actions"],
        "aws_services": ["lambda", "dynamodb", "kms"],
        "adapters": {},
        "connectors": [],
        "helpers": [],
        "parameters": ["deployment.name", "aws.region"],
        "capability_status": "ga",
        "try": {"journey_only": True},   # REQUIRE_TRY is True; journey_only needs no driver file
    }
    manifest.update(overrides)
    return manifest
