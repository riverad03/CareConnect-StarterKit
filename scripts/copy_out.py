#!/usr/bin/env python3
"""Copy-out check (00-foundations Requirement 4.5, automated part of eval E2).

Copies one module folder to a temporary directory outside the repo, creates a
fresh Python 3.12 environment from the module's own tests/requirements.txt,
and runs its tests there. If the module secretly depends on anything else in
the repo, the tests fail.

Usage:
    uv run scripts/copy_out.py 08-ehr-data
    uv run scripts/copy_out.py --all
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import CONNECTORS_DIR, EXIT_FINDINGS, EXIT_OK, MODULES_DIR, code_dirs, fail_usage, module_dirs  # noqa: E402

IGNORE = shutil.ignore_patterns(
    ".terraform", ".build", "terraform.tfstate*", "*.auto.tfvars.json", "__pycache__", ".pytest_cache", "node_modules", ".venv", "dist",
)


def run_copy_out(module: Path, python: str = "3.12") -> tuple[bool, str]:
    """Return (passed, output)."""
    requirements = module / "tests" / "requirements.txt"
    if not (module / "tests").is_dir():
        return False, f"{module.name}: no tests/ folder"
    if not requirements.exists():
        return False, f"{module.name}: tests/requirements.txt is missing (the copy-out environment is built from it)"

    with tempfile.TemporaryDirectory(prefix="careconnect-copyout-") as tmp:
        target = Path(tmp) / module.name
        shutil.copytree(module, target, ignore=IGNORE)
        command = [
            "uv", "run", "--no-project", "--isolated", "--python", python,
            "--with-requirements", "tests/requirements.txt",
            "pytest", "tests", "-q", "-p", "no:cacheprovider",
        ]
        # Without CARECONNECT_* variables, so a leftover sandbox setting can't
        # make a copied module run its sandbox tests (it has no Terraform state).
        env = {k: v for k, v in os.environ.items() if not k.startswith("CARECONNECT_")}
        result = subprocess.run(command, cwd=target, capture_output=True, text=True, check=False, env=env)
        output = (result.stdout + result.stderr).strip()
        return result.returncode == 0, output


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("module", nargs="?", help="module folder name, for example 08-ehr-data")
    parser.add_argument("--all", action="store_true", help="run for every module")
    args = parser.parse_args(argv)

    if shutil.which("uv") is None:
        return fail_usage("uv is not installed")
    if args.all:
        modules = code_dirs()
    elif args.module:
        # A module (08-ehr-data) or a connector with code (servicenow).
        path = MODULES_DIR / args.module
        if not path.is_dir():
            path = CONNECTORS_DIR / args.module
        if not path.is_dir():
            return fail_usage(f"module or connector '{args.module}' not found")
        modules = [path]
    else:
        return fail_usage("give a module name or --all")

    failed = 0
    for module in modules:
        passed, output = run_copy_out(module)
        print(f"{'PASS' if passed else 'FAIL'} copy-out {module.name}")
        if not passed:
            failed += 1
            print("  " + output.replace("\n", "\n  "))
    return EXIT_FINDINGS if failed else EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
