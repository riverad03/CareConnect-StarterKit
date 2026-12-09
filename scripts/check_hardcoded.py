#!/usr/bin/env python3
"""Fail if source files contain hardcoded environment values or secrets.

Supports eval E13 (BUSINESS_INTENT.md, Section 7.2): no hardcoded AWS account IDs,
ARNs that embed an account ID, Genesys org/object IDs, or secrets in code.
Deployment-specific values belong in the parameters file; secrets belong in
AWS Secrets Manager.

Usage:
    python3 scripts/check_hardcoded.py              # scan the default paths
    python3 scripts/check_hardcoded.py FILE [FILE]  # scan specific files

To allow a deliberate value (for example, a documented AWS-owned account ID),
add the marker "careconnect:allow-hardcoded" on the same line, with a reason.

Exit codes: 0 = clean, 1 = findings.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Directories scanned when no files are passed.
DEFAULT_PATHS = ["modules", "shared", "connectors", "scripts", ".github"]

# Directories never scanned.
SKIP_DIRS = {".git", ".venv", "node_modules", ".terraform", "__pycache__", "build", "dist"}

# File types that can hold code or configuration.
SCANNED_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yaml", ".yml",
    ".tf", ".tfvars", ".sh", ".toml", ".cfg", ".ini", ".env",
}

ALLOW_MARKER = "careconnect:allow-hardcoded"

# Git-ignored, per-deployment files that hold environment values by design
# (generated from your parameters file, or written by you for a copied module).
SKIP_NAMES = {"terraform.tfvars", "careconnect.auto.tfvars.json"}

# Synthetic data and schemas legitimately contain UUIDs, so the UUID rule
# only applies to code and infrastructure, not to these folders.
UUID_EXEMPT_PARTS = {"tests", "schemas", "journey", "fixtures"}

RULES = [
    ("AWS access key ID", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), False),
    ("Private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), False),
    (
        "Secret assigned in code",
        re.compile(
            r"(?i)\b(client_secret|secret_access_key|password|api_key|apikey|token)\b"
            r"\s*[:=]\s*[\"'][^\"'\s$<{]{8,}[\"']"
        ),
        False,
    ),
    ("ARN with account ID", re.compile(r"arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:\d{12}:"), False),
    # Excludes digits inside longer tokens such as UUIDs, version strings and timestamps.
    ("AWS account ID", re.compile(r"(?<![\w.-])\d{12}(?![\w.-])"), False),
    (
        "UUID (possible Genesys org or object ID)",
        re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"),
        True,
    ),
]


def iter_files(args: list[str]):
    if args:
        for arg in args:
            path = Path(arg).resolve()
            if path.is_file():
                yield path
        return
    for rel in DEFAULT_PATHS:
        base = REPO_ROOT / rel
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if path.is_file() and not (set(path.parts) & SKIP_DIRS):
                yield path


def scan(path: Path) -> list[str]:
    if path.suffix not in SCANNED_SUFFIXES or set(path.parts) & SKIP_DIRS or path.name in SKIP_NAMES:
        return []
    if path.resolve() == Path(__file__).resolve():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []

    uuid_exempt = bool(set(path.parts) & UUID_EXEMPT_PARTS)
    try:
        shown = path.relative_to(REPO_ROOT)
    except ValueError:
        shown = path

    findings = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if ALLOW_MARKER in line:
            continue
        for name, pattern, is_uuid_rule in RULES:
            if is_uuid_rule and uuid_exempt:
                continue
            if pattern.search(line):
                # Report the rule only; never echo the matched value.
                findings.append(f"{shown}:{lineno}: {name}")
                break  # One finding per line is enough to act on.
    return findings


def main(argv: list[str]) -> int:
    findings = [f for path in iter_files(argv) for f in scan(path)]
    if findings:
        print("Hardcoded values found (move them to the parameters file or Secrets Manager):")
        for finding in findings:
            print(f"  {finding}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
