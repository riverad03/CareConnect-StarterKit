"""Build the agent's code package for AgentCore Runtime (Linux arm64, Python 3.12).

Run from the module folder before `terraform apply`:
    uv run --python 3.12 python src/build_agent.py

It installs the locked dependencies (src/requirements.txt, with hashes) for
aarch64-manylinux into a staging folder, adds the agent code, the vendored
helpers (lib/careconnect_lib) and the payload schemas, and writes
infra/.build/agent.zip. Timestamps are fixed and entries sorted, so the same
inputs give the same zip (and Terraform uploads nothing when nothing changed).

The scenario's rules and wording aren't in the package: Terraform writes them
to the module's S3 bucket, so one package serves any deployment.

With --investigator it builds infra/.build/investigator.zip instead (the evidence investigator's runtime, used only when
investigation.enabled is true).
Needs uv (https://docs.astral.sh/uv/). A dependency without an arm64 wheel
makes uv fail with the package's name.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
OUT = MODULE / "infra" / ".build" / "agent.zip"
INVESTIGATOR_OUT = MODULE / "infra" / ".build" / "investigator.zip"
PLATFORM = "aarch64-manylinux_2_28"
PYTHON = "3.12"
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def install_dependencies(target: Path) -> None:
    subprocess.run(
        ["uv", "pip", "install", "--quiet", "--require-hashes", "--no-deps", "--only-binary", ":all:",
         "--python-platform", PLATFORM, "--python-version", PYTHON, "--target", str(target),
         "-r", str(MODULE / "src" / "requirements.txt")],
        check=True,
    )


def add_sources(target: Path) -> None:
    shutil.copy2(MODULE / "src" / "main.py", target / "main.py")
    shutil.copytree(MODULE / "src" / "agent", target / "agent", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(MODULE / "lib" / "careconnect_lib", target / "careconnect_lib",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (target / "schemas").mkdir()
    for schema in sorted((MODULE / "schemas").glob("*.schema.json")):
        shutil.copy2(schema, target / "schemas" / schema.name)


def add_investigator_sources(target: Path) -> None:
    """The evidence investigator's package (spec 04-evidence-investigation). It is the investigation package, the vendored helpers
    and the schemas, and nothing else: no `agent/` (so no policy rules), no bridge. tests/test_packaging.py proves it imports on its own.
    Its dependencies are the same locked set as the agent's (a superset; the A2A pieces are unused), so one lock file covers both."""
    shutil.copy2(MODULE / "src" / "investigator_main.py", target / "main.py")
    shutil.copytree(MODULE / "src" / "investigation", target / "investigation", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(MODULE / "lib" / "careconnect_lib", target / "careconnect_lib", ignore=shutil.ignore_patterns("__pycache__"))
    (target / "schemas").mkdir()
    for schema in sorted((MODULE / "schemas").glob("*.schema.json")):
        shutil.copy2(schema, target / "schemas" / schema.name)
def write_zip(source: Path, out: Path) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in source.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(source).as_posix(), date_time=FIXED_TIME)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    return len(files)


def main() -> int:
    investigator = "--investigator" in sys.argv[1:]
    out, add = (INVESTIGATOR_OUT, add_investigator_sources) if investigator else (OUT, add_sources)
    with tempfile.TemporaryDirectory() as staging:
        target = Path(staging) / "package"
        target.mkdir()
        try:
            install_dependencies(target)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"error: installing dependencies failed ({type(exc).__name__}); is uv installed?", file=sys.stderr)
            return 1
        add(target)
        count = write_zip(target, out)
    size = out.stat().st_size / 1_000_000
    print(f"wrote {out.relative_to(MODULE)} ({count} files, {size:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
