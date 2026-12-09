#!/usr/bin/env python3
"""Load the selected scenario pack's synthetic patients into module 08's EHR.

Usage:
    uv run scripts/load_ehr.py params/<deployment>.yaml

Reads scenario.pack from the parameters file and runs the module's own loader
(modules/08-ehr-data/src/ehr/loader.py) against journey/<pack>/data/fhir.
The table name and configuration come from the module's Terraform outputs,
so deploy the module first. Uses your current AWS credentials.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import REPO_ROOT, fail_usage, load_yaml  # noqa: E402
import params as params_tool  # noqa: E402

MODULE = REPO_ROOT / "modules" / "08-ehr-data"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        return fail_usage("usage: uv run scripts/load_ehr.py params/<deployment>.yaml")
    params_path = Path(argv[0])
    if not params_path.exists():
        return fail_usage(f"{params_path} not found")
    data = load_yaml(params_path)
    findings = params_tool.validate(data)
    if findings:
        return params_tool.report(findings, f"{params_path}: invalid parameters")
    resolved = params_tool.apply_defaults(params_tool.load_json(params_tool.SCHEMA_PATH), data)
    bundles = REPO_ROOT / "journey" / resolved["scenario"]["pack"] / "data" / "fhir"
    if not bundles.is_dir():
        return fail_usage(f"{bundles} not found")

    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(MODULE / "src"), str(MODULE / "lib")])}
    command = [sys.executable, "-m", "ehr.loader", "--bundles", str(bundles), "--region", resolved["aws"]["region"]]
    return subprocess.run(command, cwd=MODULE, env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
