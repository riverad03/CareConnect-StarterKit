#!/usr/bin/env python3
"""Check that every module README has the required sections, in order (00-foundations Requirement 3).

Required "## " sections come from BUSINESS_INTENT.md Section 6.5 and
scripts/templates/module-README.md. Extra sections between or after them are allowed.
Also checked (00-module-contract Requirements 4.3 and 7.2): the demo-only
banner, and one Mermaid diagram identical to architecture.mmd.
For the doors (00-standalone-modules Requirement 8), required while
REQUIRE_DOORS is True: "Try it on its own" right after "Try it", and in
"What this demonstrates" a **Where Genesys meets AWS:** line linking lines of a
module file that mention "meet", and a **See it run:** line.

Usage:
    uv run scripts/check_readmes.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import MODULES_DIR, module_dirs, rel, report  # noqa: E402

REQUIRED_SECTIONS = [
    "What this demonstrates",
    "Where it fits in the journey",
    "Architecture",
    "Prerequisites",
    "Deploy",
    "Try it",
    "Try it on its own",
    "Adapt it to your use case",
    "Teardown",
    "Cost",
    "Capability status",
    "Optional connectors",
    "Related Genesys blueprints",
]

# Sections and lines for the four doors (00-standalone-modules design 6 and 10).
# With REQUIRE_DOORS True (every module has them) they're required. Passing
# require_doors=False checks them only when present: a door section must sit in
# its place in SECTION_ORDER, and an Explore line must be valid.
REQUIRE_DOORS = True
DOOR_SECTIONS = ["Try it on its own"]
SECTION_ORDER = REQUIRED_SECTIONS

HEADING = re.compile(r"^##\s+(.+?)\s*#*\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")


def headings(text: str) -> list[str]:
    """Return "## " headings, ignoring anything inside fenced code blocks."""
    found, in_fence = [], False
    for line in text.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            match = HEADING.match(line)
            if match:
                found.append(match.group(1).strip())
    return found


def check_text(text: str, require_doors: bool | None = None) -> list[str]:
    require_doors = REQUIRE_DOORS if require_doors is None else require_doors
    present = headings(text)
    required = [s for s in REQUIRED_SECTIONS if require_doors or s not in DOOR_SECTIONS]
    problems = [f"missing section '{s}'" for s in SECTION_ORDER if s in required and s not in present]
    order = [s for s in present if s in SECTION_ORDER]
    expected_order = [s for s in SECTION_ORDER if s in present]
    if order != expected_order:
        problems.append("sections out of order; expected: " + " · ".join(expected_order))
    return problems


WHERE_LINE = "**Where Genesys meets AWS:**"
SEE_LINE = "**See it run:**"
LINE_LINK = re.compile(r"\]\(([^)#\s]+)#L(\d+)(?:-L(\d+))?\)")


def section_body(text: str, title: str) -> str:
    """The lines under "## <title>" up to the next "## " heading (outside code fences)."""
    lines, inside, in_fence = [], False, False
    for line in text.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
        heading = None if in_fence else HEADING.match(line)
        if heading:
            inside = heading.group(1).strip() == title
            continue
        if inside:
            lines.append(line)
    return "\n".join(lines)


def check_explore(text: str, module_dir: Path, require_doors: bool | None = None) -> list[str]:
    """The Explore lines in "What this demonstrates" (design 6): checked when present, required with REQUIRE_DOORS."""
    require_doors = REQUIRE_DOORS if require_doors is None else require_doors
    body = section_body(text, "What this demonstrates").splitlines()
    problems = []
    where = [line for line in body if line.lstrip().startswith(WHERE_LINE)]
    if not where and require_doors:
        problems.append(f"'What this demonstrates' has no {WHERE_LINE} line")
    for line in where:
        link = LINE_LINK.search(line)
        if not link:
            problems.append(f"the {WHERE_LINE} line needs a link to lines in a module file ([..](<path>#L<a>-L<b>))")
            continue
        target = (module_dir / link.group(1)).resolve()
        start = int(link.group(2))
        end = int(link.group(3) or start)
        if module_dir.resolve() not in target.parents or not target.is_file():
            problems.append(f"the {WHERE_LINE} link points to {link.group(1)}, which isn't a file in the module")
            continue
        file_lines = target.read_text(encoding="utf-8").splitlines()
        if not 1 <= start <= end <= len(file_lines):
            problems.append(f"the {WHERE_LINE} link's lines L{start}-L{end} are outside {link.group(1)} "
                            f"({len(file_lines)} lines)")
            continue
        if "meet" not in "\n".join(file_lines[start - 1:end]).lower():
            problems.append(f"lines L{start}-L{end} of {link.group(1)} don't hold the comment marking "
                            "where Genesys Cloud and AWS meet")
    if require_doors and not any(line.lstrip().startswith(SEE_LINE) for line in body):
        problems.append(f"'What this demonstrates' has no {SEE_LINE} line")
    return problems


MERMAID = re.compile(r"```mermaid\n(.*?)```", re.S)
BANNER_PARTS = ("Demo only", "not HIPAA compliant as delivered")


def diagram_body(mmd: str) -> str:
    """The diagram without %% comment lines, whitespace-trimmed."""
    return "\n".join(line for line in mmd.strip().splitlines() if not line.lstrip().startswith("%%")).strip()


def check_banner(text: str) -> list[str]:
    return [] if all(part in text for part in BANNER_PARTS) else [
        "missing the banner (demo only, synthetic data, not HIPAA compliant as delivered)"]


def check_diagram(text: str, mmd: str | None) -> list[str]:
    """The README embeds exactly one Mermaid block, identical to architecture.mmd (00-module-contract 7.2)."""
    blocks = MERMAID.findall(text)
    if mmd is None:
        return ["architecture.mmd is missing"]
    if len(blocks) != 1:
        return [f"expected one mermaid diagram, found {len(blocks)}"]
    if blocks[0].strip() != diagram_body(mmd):
        return ["the mermaid diagram differs from architecture.mmd (architecture.mmd is the source; copy it in)"]
    return []


def check(modules_dir: Path = MODULES_DIR) -> list[str]:
    findings = []
    for module in module_dirs(modules_dir):
        readme = module / "README.md"
        shown = rel(readme, modules_dir.parent)
        if not readme.exists():
            findings.append(f"{shown}: missing")
            continue
        text = readme.read_text(encoding="utf-8")
        mmd_path = module / "architecture.mmd"
        mmd = mmd_path.read_text(encoding="utf-8") if mmd_path.exists() else None
        problems = check_text(text) + check_banner(text) + check_diagram(text, mmd) + check_explore(text, module)
        findings.extend(f"{shown}: {p}" for p in problems)
    return findings


def main() -> int:
    return report(check(), "Module README problems:")


if __name__ == "__main__":
    sys.exit(main())
