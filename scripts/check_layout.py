#!/usr/bin/env python3
"""Check every module's folder layout against the module contract (00-module-contract Requirement 2).

Required: README.md, module.yaml, architecture.mmd, infra/, tests/ with requirements.txt.
Conditional: lib/ exactly when module.yaml lists helpers; src/ and schemas/ when used.
Allowed optional entries: flows/, web/, policy/, src/, schemas/, pytest.ini,
architecture.png. Anything else at the top level needs a contract change
(see modules/README.md). Generated, git-ignored entries are skipped.

Usage:
    uv run scripts/check_layout.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import MODULES_DIR, load_yaml, module_dirs, rel, report  # noqa: E402

REQUIRED_FILES = ("README.md", "module.yaml", "architecture.mmd")
REQUIRED_DIRS = ("infra", "tests")
OPTIONAL = {
    "src": "dir", "lib": "dir", "schemas": "dir",
    "flows": "dir",    # Architect flow templates
    "web": "dir",      # local test pages
    "policy": "dir",   # policy documents
    "pytest.ini": "file",
    "architecture.png": "file",  # rendered by scripts/render_diagrams.py
}
GENERATED = {"__pycache__", ".pytest_cache", ".DS_Store", ".terraform", ".build", ".venv"}


def check_module(module: Path) -> list[str]:
    shown = rel(module, module.parent.parent)
    findings = []
    for name in REQUIRED_FILES:
        if not (module / name).is_file():
            findings.append(f"{shown}: missing {name}")
    for name in REQUIRED_DIRS:
        if not (module / name).is_dir():
            findings.append(f"{shown}: missing {name}/")
    if (module / "tests").is_dir() and not (module / "tests" / "requirements.txt").is_file():
        findings.append(f"{shown}: missing tests/requirements.txt (copy-out builds its environment from it)")

    for entry in sorted(module.iterdir()):
        name = entry.name
        if name in GENERATED or name in REQUIRED_FILES or name in REQUIRED_DIRS:
            continue
        kind = OPTIONAL.get(name)
        if kind is None:
            findings.append(f"{shown}: '{name}' isn't part of the module contract (allowed: {', '.join(sorted(OPTIONAL))})")
        elif (kind == "dir") != entry.is_dir():
            findings.append(f"{shown}: '{name}' should be a {'folder' if kind == 'dir' else 'file'}")

    manifest = (load_yaml(module / "module.yaml") or {}) if (module / "module.yaml").is_file() else {}
    helpers = manifest.get("helpers") or []
    has_lib = (module / "lib").is_dir()
    if helpers and not has_lib:
        findings.append(f"{shown}: module.yaml lists helpers but lib/ is missing (run scripts/sync_helpers.py)")
    if has_lib and not helpers:
        findings.append(f"{shown}: lib/ exists but module.yaml lists no helpers")
    return findings


def check(modules_dir: Path = MODULES_DIR) -> list[str]:
    return [f for module in module_dirs(modules_dir) for f in check_module(module)]


def main() -> int:
    return report(check(), "Module layout problems:")


if __name__ == "__main__":
    sys.exit(main())
