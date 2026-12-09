#!/usr/bin/env python3
"""Render each module's architecture.mmd to architecture.png (00-module-contract Requirement 7).

architecture.mmd is the source of truth; README.md embeds the same Mermaid
text (check_readmes.py enforces that), and GitHub renders it. The PNG is for
publishing formats that need an image. It's git-ignored until the Genesys
Developer Center blueprint format is agreed.

Needs Node.js 18.19+ (npx). The renderer version is pinned.

Usage:
    uv run scripts/render_diagrams.py                   # every module
    uv run scripts/render_diagrams.py --module 08-ehr-data
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import EXIT_FINDINGS, EXIT_OK, MODULES_DIR, fail_usage, module_dirs  # noqa: E402

# Newest release that supports Node 18 (12.x needs Node 22.13+).
MERMAID_CLI = "@mermaid-js/mermaid-cli@11.17.1"


def render(module: Path) -> tuple[bool, str]:
    source = module / "architecture.mmd"
    if not source.exists():
        return False, f"{module.name}: architecture.mmd is missing"
    command = ["npx", "-y", MERMAID_CLI, "-i", str(source), "-o", str(module / "architecture.png"),
               "-b", "white", "-w", "1600", "-q"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    return result.returncode == 0, (result.stdout + result.stderr).strip()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--module", help="one module folder name, for example 08-ehr-data")
    args = parser.parse_args(argv)
    if shutil.which("npx") is None:
        return fail_usage("npx (Node.js 18.19 or later) is required")
    modules = [MODULES_DIR / args.module] if args.module else module_dirs()
    failed = 0
    for module in modules:
        ok, output = render(module)
        print(f"{'ok  ' if ok else 'FAIL'} {module.name}/architecture.png")
        if not ok:
            failed += 1
            print("  " + output.replace("\n", "\n  "))
    return EXIT_FINDINGS if failed else EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
