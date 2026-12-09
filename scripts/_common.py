"""Small utilities shared by the repo tooling scripts in this folder.

These are repo tooling only. Module code never imports from scripts/.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
MODULES_DIR = REPO_ROOT / "modules"
SHARED_PY_DIR = REPO_ROOT / "shared" / "python" / "careconnect_lib"

# Exit codes used by every script.
EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2


def load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


CONNECTORS_DIR = REPO_ROOT / "connectors"


def connector_dirs(connectors_dir: Path = CONNECTORS_DIR) -> list[Path]:
    """Connectors with their own code and infra have a connector.yaml (README-only connectors don't)."""
    if not connectors_dir.exists():
        return []
    return sorted(p for p in connectors_dir.iterdir() if p.is_dir() and (p / "connector.yaml").exists())


def code_dirs() -> list[Path]:
    """Everything that ships code, tests and infra: the modules, then the connectors that have code."""
    return module_dirs() + connector_dirs()


def manifest_path(folder: Path) -> Path:
    """module.yaml for a module, connector.yaml for a connector."""
    return folder / ("connector.yaml" if (folder / "connector.yaml").exists() else "module.yaml")


def module_dirs(modules_dir: Path = MODULES_DIR) -> list[Path]:
    """Module folders are named NN-name. Anything else (README.md, templates) is ignored."""
    if not modules_dir.exists():
        return []
    return sorted(
        p for p in modules_dir.iterdir()
        if p.is_dir() and len(p.name) > 3 and p.name[:2].isdigit() and p.name[2] == "-"
    )


def rel(path: Path, root: Path = REPO_ROOT) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def report(findings: list[str], heading: str) -> int:
    """Print findings one per line and return the matching exit code."""
    if findings:
        print(heading)
        for finding in findings:
            print(f"  {finding}")
        return EXIT_FINDINGS
    return EXIT_OK


def fail_usage(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return EXIT_USAGE
