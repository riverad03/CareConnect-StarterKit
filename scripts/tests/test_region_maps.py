"""Modules' Terraform region maps match the shared Python one (00-module-contract Requirement 5.3).

Terraform can't import Python, so modules that need Genesys Cloud domains in
Terraform (01-front-door, 09-agent-app) keep their own region -> domain map.
This test keeps every map in step with shared/python/careconnect_lib/genesys.py.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MAPS = ["modules/01-front-door/infra/main.tf", "modules/09-agent-app/infra/main.tf"]


def shared_domains() -> dict[str, str]:
    source = REPO / "shared" / "python" / "careconnect_lib" / "genesys.py"
    spec = importlib.util.spec_from_file_location("shared_genesys_for_region_test", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.DOMAINS


def terraform_domains(path: str) -> dict[str, str]:
    text = (REPO / path).read_text(encoding="utf-8")
    return dict(re.findall(r'"([a-z]{2}-[a-z]+-\d)"\s*=\s*\{\s*domain\s*=\s*"([^"]+)"', text))


@pytest.mark.parametrize("path", MAPS)
def test_module_map_matches_shared_helper(path):
    tf = terraform_domains(path)
    assert tf, f"region map not found in {path}"
    assert tf == shared_domains()
