#!/usr/bin/env python3
"""Run every automated CareConnect check, the same way CI does (00-foundations Requirement 6).

Usage:
    uv run scripts/check_all.py            # everything, including copy-out
    uv run scripts/check_all.py --fast     # skip copy-out (CI runs it as a separate job)
    uv run scripts/check_all.py --list     # show the checks

Exits 0 when every check passes, 1 if any fails. Needs no AWS or Genesys
credentials. Terraform checks are skipped (with a note) when no module has
an infra/ folder yet.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import EXIT_FINDINGS, EXIT_OK, REPO_ROOT, code_dirs, module_dirs, rel  # noqa: E402

PY = sys.executable


@dataclass
class Check:
    name: str
    evals: str
    run: Callable[[], tuple[bool, str]]


def scrubbed_env() -> dict[str, str]:
    """The environment for module tests: every CARECONNECT_* variable removed.

    Sandbox tests are opt-in through CARECONNECT_SANDBOX=1. A value left in
    the shell from a sandbox run must not change what check_all or CI report
    (00-module-contract Requirement 6.2).
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("CARECONNECT_")}


def cmd(*args: str, cwd: Path = REPO_ROOT, env: dict[str, str] | None = None) -> tuple[bool, str]:
    result = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, check=False, env=env)
    return result.returncode == 0, (result.stdout + result.stderr).strip()


def script(name: str, *args: str) -> Callable[[], tuple[bool, str]]:
    return lambda: cmd(PY, str(REPO_ROOT / "scripts" / name), *args)


def infra_dirs() -> list[Path]:
    return [m / "infra" for m in code_dirs() if (m / "infra").is_dir()]


def terraform() -> tuple[bool, str]:
    dirs = infra_dirs()
    if not dirs:
        return True, "skipped: no module infra/ folders yet"
    if shutil.which("terraform") is None:
        return False, "terraform is not installed (required: 1.9 or later)"
    problems = []
    for d in dirs:
        for args in (("fmt", "-check", "-recursive"), ("init", "-backend=false", "-input=false"), ("validate", "-no-color")):
            ok, out = cmd("terraform", f"-chdir={d}", *args)
            if not ok:
                problems.append(f"{rel(d)}: terraform {args[0]} failed\n{out}")
                break
    return not problems, "\n".join(problems)


def checkov() -> tuple[bool, str]:
    dirs = infra_dirs()
    if not dirs:
        return True, "skipped: no module infra/ folders yet"
    args = [PY, "-m", "checkov.main", "--framework", "terraform", "--compact", "--quiet",
            "--external-checks-dir", str(REPO_ROOT / "scripts" / "checkov")]
    for d in dirs:
        args += ["-d", str(d)]
    return cmd(*args)


def unit_tests() -> tuple[bool, str]:
    return cmd(PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", env=scrubbed_env())


def module_tests() -> tuple[bool, str]:
    outputs, ok_all = [], True
    modules = code_dirs()
    if not modules:
        return True, "no modules yet"
    for module in modules:
        if not (module / "tests").is_dir():
            outputs.append(f"{module.name}: no tests/ folder")
            ok_all = False
            continue
        # Each module's own pinned test environment (tests/requirements.txt), as in
        # copy-out, so a module can pin what it needs (module 04 needs a newer boto3
        # for bedrock-agentcore than the repo tooling's). uv caches the environments.
        ok, out = cmd("uv", "run", "--no-project", "--quiet", "--python", "3.12",
                      "--with-requirements", "tests/requirements.txt",
                      "pytest", "tests", "-q", "-p", "no:cacheprovider", cwd=module, env=scrubbed_env())
        if not ok:
            ok_all = False
            outputs.append(f"{module.name}:\n{out}")
    return ok_all, "\n".join(outputs) if outputs else f"{len(modules)} module(s)"


NODE_MAJOR = 22
NODE_CANDIDATES = ("/opt/homebrew/opt/node@22/bin", "/usr/local/opt/node@22/bin")


def node22_bin() -> Path | None:
    """A folder holding Node 22's node and npx: the PATH's node if it's 22, else a Homebrew node@22."""
    for folder in [str(Path(p).parent) for p in [shutil.which("node")] if p] + list(NODE_CANDIDATES):
        node = Path(folder) / "node"
        if not node.exists():
            continue
        ok, out = cmd(str(node), "--version")
        if ok and out.lstrip("v").split(".")[0] == str(NODE_MAJOR):
            return Path(folder)
    return None


def app_tests() -> tuple[bool, str]:
    """Typecheck and test each module's web app (web/package.json). Skipped, not failed, without Node 22; CI installs it."""
    apps = [m / "web" for m in module_dirs() if (m / "web" / "package.json").is_file()]
    if not apps:
        return True, "no apps"
    folder = node22_bin()
    if folder is None:
        return True, f"skipped: Node {NODE_MAJOR} not found ({len(apps)} app(s) not tested)"
    env = {**scrubbed_env(), "PATH": f"{folder}{os.pathsep}{os.environ.get('PATH', '')}"}
    outputs, ok_all = [], True
    for app in apps:
        steps = [] if (app / "node_modules").is_dir() else [("npm", "ci", "--no-audit", "--no-fund")]
        steps += [("npx", "tsc", "--noEmit"), ("npx", "vitest", "run")]
        for step in steps:
            ok, out = cmd(str(folder / step[0]), *step[1:], cwd=app, env=env)
            if not ok:
                ok_all = False
                outputs.append(f"{rel(app, REPO_ROOT)}: {' '.join(step)}\n{out[-3000:]}")
                break
    return ok_all, "\n".join(outputs) if outputs else f"{len(apps)} app(s)"


def copy_out() -> tuple[bool, str]:
    if not module_dirs():
        return True, "no modules yet"
    return script("copy_out.py", "--all")()


CHECKS = [
    Check("Hardcoded values", "E13", script("check_hardcoded.py")),
    Check("Secret scan", "E13", script("check_secrets.py")),
    Check("Parameters example", "E4", script("params.py", "validate", "params/example.yaml")),
    Check("Module manifests", "E2", script("check_manifests.py")),
    Check("Module layout", "E2", script("check_layout.py")),
    Check("Module READMEs", "E17", script("check_readmes.py")),
    Check("Vendored helper drift", "E2", script("sync_helpers.py", "--check")),
    Check("Module isolation", "E2", script("check_isolation.py")),
    Check("Payload contracts", "E6", script("check_contracts.py")),
    Check("Scenario swap", "E3", script("check_scenario_swap.py")),
    Check("Terraform fmt/validate", "E13", terraform),
    Check("Terraform policy (Checkov)", "E13", checkov),
    Check("Tooling and helper tests", "P4", unit_tests),
    Check("Module tests", "E2, E5", module_tests),
    Check("App tests", "E5, E6", app_tests),
]
COPY_OUT = Check("Copy-out", "E2", copy_out)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fast", action="store_true", help="skip copy-out")
    parser.add_argument("--list", action="store_true", help="list checks and exit")
    args = parser.parse_args(argv)

    checks = CHECKS if args.fast else CHECKS + [COPY_OUT]
    if args.list:
        for c in checks:
            print(f"{c.name} ({c.evals})")
        return EXIT_OK

    failed = []
    for c in checks:
        start = time.monotonic()
        ok, output = c.run()
        seconds = time.monotonic() - start
        note = f" ({output})" if ok and output.startswith(("skipped", "no modules")) or output.endswith("module(s)") else ""
        print(f"{'PASS' if ok else 'FAIL'}  {c.name} [{c.evals}] {seconds:.1f}s{note}")
        if not ok:
            failed.append(c.name)
            print("      " + output.replace("\n", "\n      "))
    print()
    if failed:
        print(f"{len(failed)} check(s) failed: {', '.join(failed)}")
        return EXIT_FINDINGS
    print(f"All {len(checks)} checks passed")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
