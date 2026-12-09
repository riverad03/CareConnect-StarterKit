#!/usr/bin/env python3
"""Fail if module code reaches outside its own folder (00-foundations Requirement 4.4, eval E2).

A module must work after it's copied out of the repo, so nothing under
modules/NN-name/ may depend on files outside that folder:

- Python: no "import shared"/"import scripts", no relative imports that climb
  above the module root, and no sys.path edits (use pytest's "pythonpath"
  setting or the Lambda package layout instead).
- TypeScript/JavaScript: no import/require paths that resolve outside the folder.
- Terraform: no local module sources outside the folder.

Usage:
    uv run scripts/check_isolation.py
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import MODULES_DIR, code_dirs, module_dirs, rel, report  # noqa: E402

FORBIDDEN_TOP_LEVEL = {"shared", "scripts"}
SKIP_DIRS = {"node_modules", ".terraform", "__pycache__", ".venv", "dist", "build"}

JS_SPECIFIER = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(\s*|\brequire\s*\(\s*|^\s*import\s+)['"]([^'"]+)['"]""",
    re.MULTILINE,
)
TF_SOURCE = re.compile(r"""^\s*source\s*=\s*"(\.{1,2}/[^"]*)\"""", re.MULTILINE)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _files(module: Path, suffixes: tuple[str, ...]):
    for path in module.rglob("*"):
        if path.is_file() and path.suffix in suffixes and not (set(path.relative_to(module).parts) & SKIP_DIRS):
            yield path


def check_python(module: Path) -> list[str]:
    findings = []
    for path in _files(module, (".py",)):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            findings.append(f"{rel(path)}:{exc.lineno}: syntax error")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in FORBIDDEN_TOP_LEVEL:
                        findings.append(f"{rel(path)}:{node.lineno}: imports '{alias.name}' from outside the module")
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module and node.module.split(".")[0] in FORBIDDEN_TOP_LEVEL:
                    findings.append(f"{rel(path)}:{node.lineno}: imports '{node.module}' from outside the module")
                elif node.level > 0:
                    target = path.parent
                    for _ in range(node.level - 1):
                        target = target.parent
                    if not _inside(target, module):
                        findings.append(f"{rel(path)}:{node.lineno}: relative import climbs above the module folder")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                owner = node.func.value
                if (
                    node.func.attr in {"insert", "append", "extend"}
                    and isinstance(owner, ast.Attribute)
                    and owner.attr == "path"
                    and isinstance(owner.value, ast.Name)
                    and owner.value.id == "sys"
                ):
                    findings.append(f"{rel(path)}:{node.lineno}: edits sys.path (use pytest pythonpath or the package layout)")
    return findings


def check_js(module: Path) -> list[str]:
    findings = []
    for path in _files(module, (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")):
        text = path.read_text(encoding="utf-8")
        for match in JS_SPECIFIER.finditer(text):
            spec = match.group(1)
            if spec.startswith(".") and not _inside(path.parent / spec, module):
                line = text.count("\n", 0, match.start()) + 1
                findings.append(f"{rel(path)}:{line}: imports '{spec}' from outside the module")
    return findings


def check_terraform(module: Path) -> list[str]:
    findings = []
    for path in _files(module, (".tf",)):
        text = path.read_text(encoding="utf-8")
        for match in TF_SOURCE.finditer(text):
            if not _inside(path.parent / match.group(1), module):
                line = text.count("\n", 0, match.start()) + 1
                findings.append(f"{rel(path)}:{line}: module source '{match.group(1)}' is outside the module")
    return findings


def check(modules_dir: Path | None = None) -> list[str]:
    findings: list[str] = []
    # Default: every module and every connector with code (connector.yaml).
    for module in (module_dirs(modules_dir) if modules_dir else code_dirs()):
        findings += check_python(module) + check_js(module) + check_terraform(module)
    return findings


def main() -> int:
    return report(check(), "Module isolation problems:")


if __name__ == "__main__":
    sys.exit(main())
