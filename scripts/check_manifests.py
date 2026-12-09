#!/usr/bin/env python3
"""Validate every modules/NN-name/module.yaml (00-foundations Requirement 2).

Checks:
- the manifest matches scripts/schemas/module.schema.json
- the folder name equals "<id>-<name>"
- every depends_on module exists
- every helper exists in shared/python/careconnect_lib/
- outputs equals the keys infra/ssm.tf publishes (00-module-contract Requirement 3)
- every other module's output the infra reads is declared in depends_on and
  published by that module (reads through a <name>_path local, a literal path,
  local.outputs_of["NN"] and its aliases, or a by-path data source and its zipmap alias)
- every read of an optional dependency has a fallback: a lookup default or an
  override variable (var.<x> != null ? var.<x> : ...)
- every required dependency is named by some precondition's error_message in
  infra/*.tf ("Deploy <NN-name> first ...")

Usage:
    uv run scripts/check_manifests.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import MODULES_DIR, REPO_ROOT, SHARED_PY_DIR, load_json, load_yaml, module_dirs, rel, report  # noqa: E402

SCHEMA_PATH = REPO_ROOT / "scripts" / "schemas" / "module.schema.json"


def check(modules_dir: Path = MODULES_DIR, shared_dir: Path = SHARED_PY_DIR) -> list[str]:
    validator = Draft202012Validator(load_json(SCHEMA_PATH))
    modules = module_dirs(modules_dir)
    names = {m.name for m in modules}
    findings: list[str] = []
    manifests: dict[str, dict] = {}

    for module in modules:
        manifest_path = module / "module.yaml"
        shown = rel(manifest_path, modules_dir.parent)
        if not manifest_path.exists():
            findings.append(f"{shown}: missing")
            continue
        try:
            manifest = load_yaml(manifest_path)
        except Exception as exc:  # noqa: BLE001
            findings.append(f"{shown}: not valid YAML ({type(exc).__name__})")
            continue

        errors = sorted(validator.iter_errors(manifest), key=lambda e: list(e.absolute_path))
        for error in errors:
            path = ".".join(str(p) for p in error.absolute_path) or "(root)"
            findings.append(f"{shown}: {path}: {error.message}")
        if errors:
            continue

        expected = f"{manifest['id']}-{manifest['name']}"
        if module.name != expected:
            findings.append(f"{shown}: folder is '{module.name}' but id and name give '{expected}'")

        for dep in manifest["depends_on"]:
            if dep["module"] not in names:
                findings.append(f"{shown}: depends_on module '{dep['module']}' does not exist")
            if dep["module"] == module.name:
                findings.append(f"{shown}: module depends on itself")

        for helper in manifest["helpers"]:
            if not (shared_dir / f"{helper}.py").exists():
                findings.append(f"{shown}: helper '{helper}' not found in {rel(shared_dir, modules_dir.parent)}")

        manifests[module.name] = manifest

    for name, manifest in manifests.items():
        findings.extend(terraform_findings(modules_dir / name, manifest, manifests, modules_dir))
    findings.extend(participant_data_findings(manifests, modules_dir))
    findings.extend(try_findings(manifests, modules_dir))
    return findings


# --------------------------------------------------------------------------- manifest vs Terraform
#
# The module contract (modules/README.md) prescribes how outputs are published
# and read, so simple patterns are enough:
#   published:  infra/ssm.tf  locals { published = { <key> = ... } }
#   read (1):   <name>_path = "/careconnect/${var.deployment_name}/<NN-module>"
#               then "${local.<name>_path}/<key>"
#   read (2):   the literal "/careconnect/${var.deployment_name}/<NN-module>/<key>"
#   read (3):   local.outputs_of["<NN-module>"] (03, 04, 05, 09), as
#               lookup(local.outputs_of["<NN>"], "<key>", ...) or local.outputs_of["<NN>"]["<key>"],
#               or through an alias: <alias> = local.outputs_of["<NN>"] (or lookup(local.outputs_of, "<NN>", ...))
#               then lookup(local.<alias>, "<key>", ...)
#   read (4):   data "aws_ssm_parameters_by_path" "<ds>" { path = "/careconnect/${var.deployment_name}/<NN>" }
#               with <alias> = zipmap(... data.aws_ssm_parameters_by_path.<ds>.names ...)
#               then lookup(local.<alias>, "<key>", ...)
#
# Optional dependencies need a fallback for every read: a lookup( with a third
# argument (the default), or an override variable on the same line
# (var.<x> != null ? var.<x> : ...). Required dependencies need a precondition
# whose error_message names the dependency's folder ("Deploy <NN-name> first ...").

MODULE = r"(\d{2}-[a-z0-9-]+)"
KEY = r"([a-z][a-z0-9_]*)"
PATH_LOCAL = re.compile(r'(\w+_path)\s*=\s*"/careconnect/\$\{var\.deployment_name\}/' + MODULE + '"')
PATH_USE = re.compile(r'"\$\{local\.(\w+_path)\}/' + KEY + '"')
LITERAL_READ = re.compile(r'"/careconnect/\$\{var\.deployment_name\}/' + MODULE + "/" + KEY + '"')
OUTPUTS_OF_LOOKUP = re.compile(r'lookup\(\s*local\.outputs_of\["' + MODULE + r'"\]\s*,\s*"' + KEY + '"')
OUTPUTS_OF_INDEX = re.compile(r'local\.outputs_of\["' + MODULE + r'"\]\["' + KEY + r'"\]')
OUTPUTS_OF_ALIAS = re.compile(
    r'(\w+)\s*=\s*(?:local\.outputs_of\["' + MODULE + r'"\]|lookup\(\s*local\.outputs_of\s*,\s*"' + MODULE + '")')
DATA_SOURCE = re.compile(
    r'data\s+"aws_ssm_parameters_by_path"\s+"(\w+)"\s*\{[^}]*?\bpath\s*=\s*'
    r'(?:"/careconnect/\$\{var\.deployment_name\}/' + MODULE + r'"|local\.(\w+_path))', re.S)
ZIPMAP_ALIAS = re.compile(r'(\w+)\s*=\s*zipmap\((?:(?!\n\s*\w+\s*=).){0,300}?data\.aws_ssm_parameters_by_path\.(\w+)\.names', re.S)
ALIAS_LOOKUP = re.compile(r'lookup\(\s*local\.(\w+)\s*,\s*"' + KEY + '"')
VAR_OVERRIDE = re.compile(r"var\.\w+\s*!=\s*null\s*\?")
ERROR_MESSAGE = re.compile(r"error_message\s*=\s*(.*)$", re.M)


class Read(NamedTuple):
    module: str
    key: str
    line: str           # the source line holding the read, stripped
    fallback: bool      # inside lookup( with a default, or on a line with var.<x> != null ?


def published_keys(ssm_tf: str) -> set[str]:
    match = re.search(r"published\s*=\s*\{(.*?)\n\s*\}\s*\n\s*\}", ssm_tf, re.S)
    if not match:
        return set()
    body = re.sub(r"#.*", "", match.group(1))
    return set(re.findall(r"^\s*([a-z][a-z0-9_]*)\s*=", body, re.M))


def _line_at(text: str, pos: int) -> str:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    return text[start:end if end != -1 else len(text)]


def _enclosing_open_paren(text: str, pos: int) -> int:
    """Index of the innermost '(' still open at pos, or -1."""
    depth = 0
    for i in range(pos - 1, -1, -1):
        if text[i] == ")":
            depth += 1
        elif text[i] == "(":
            if depth == 0:
                return i
            depth -= 1
    return -1


def _argument_count(text: str, open_paren: int) -> int:
    """Number of non-empty top-level arguments of the call whose '(' is at open_paren."""
    args, current, depth, i = [], [], 0, open_paren + 1
    while i < len(text):
        c = text[i]
        if c == '"':
            end = i + 1
            while end < len(text) and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            current.append(text[i:end + 1])
            i = end + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif c == "," and depth == 0:
            args.append("".join(current))
            current = []
            i += 1
            continue
        current.append(c)
        i += 1
    args.append("".join(current))
    return sum(1 for a in args if a.strip())


def _has_fallback(text: str, pos: int) -> bool:
    if VAR_OVERRIDE.search(_line_at(text, pos)):
        return True
    paren = _enclosing_open_paren(text, pos)
    if paren < 0 or not text[:paren].rstrip().endswith("lookup"):
        return False
    return VAR_OVERRIDE.search(_line_at(text, paren)) is not None or _argument_count(text, paren) >= 3


def terraform_reads(infra: Path) -> list[Read]:
    text = "\n".join(p.read_text(encoding="utf-8") for p in sorted(infra.glob("*.tf")))
    path_modules = dict(PATH_LOCAL.findall(text))
    found: list[tuple[str, str, int]] = []   # (module, key, position of the read)

    for m in PATH_USE.finditer(text):
        if m.group(1) in path_modules:
            found.append((path_modules[m.group(1)], m.group(2), m.start()))
    for m in LITERAL_READ.finditer(text):
        found.append((m.group(1), m.group(2), m.start()))
    for pattern in (OUTPUTS_OF_LOOKUP, OUTPUTS_OF_INDEX):
        for m in pattern.finditer(text):
            found.append((m.group(1), m.group(2), m.start(1)))

    aliases: dict[str, str] = {}
    for m in OUTPUTS_OF_ALIAS.finditer(text):
        aliases[m.group(1)] = m.group(2) or m.group(3)
    sources = {}
    for m in DATA_SOURCE.finditer(text):
        module = m.group(2) or path_modules.get(m.group(3) or "")
        if module:
            sources[m.group(1)] = module
    for m in ZIPMAP_ALIAS.finditer(text):
        if m.group(2) in sources:
            aliases[m.group(1)] = sources[m.group(2)]
    for m in ALIAS_LOOKUP.finditer(text):
        if m.group(1) in aliases:
            found.append((aliases[m.group(1)], m.group(2), m.start(1)))

    reads = {(module, key, pos) for module, key, pos in found}
    return sorted(
        Read(module, key, _line_at(text, pos).strip(), _has_fallback(text, pos))
        for module, key, pos in reads
    )


def optional_fallback_findings(shown: str, reads: list[Read], optional: set[str]) -> list[str]:
    """Every read of an optional dependency needs a lookup default or an override variable."""
    return [
        f"{shown}: {r.module}/{r.key} comes from an optional dependency but has no fallback "
        f"(a lookup default or an override variable): {r.line}"
        for r in reads if r.module in optional and not r.fallback
    ]


def required_precondition_findings(shown: str, infra: Path, required: set[str]) -> list[str]:
    """Every required dependency is named by some precondition's error_message."""
    text = "\n".join(p.read_text(encoding="utf-8") for p in sorted(infra.glob("*.tf")))
    messages = ERROR_MESSAGE.findall(text)
    return [
        f"{shown}: {dep} is required but no precondition names it "
        f"(add a terraform_data precondition: 'Deploy {dep} first ...')"
        for dep in sorted(required) if not any(dep in msg for msg in messages)
    ]


def terraform_findings(module: Path, manifest: dict, manifests: dict[str, dict], modules_dir: Path) -> list[str]:
    infra = module / "infra"
    if not infra.is_dir():
        return []
    shown = rel(module / "module.yaml", modules_dir.parent)
    findings = []

    ssm_tf = infra / "ssm.tf"
    published = published_keys(ssm_tf.read_text(encoding="utf-8")) if ssm_tf.exists() else set()
    declared = set(manifest.get("outputs", []))
    for key in sorted(published - declared):
        findings.append(f"{shown}: infra/ssm.tf publishes '{key}', which isn't listed in outputs")
    for key in sorted(declared - published):
        findings.append(f"{shown}: outputs lists '{key}', which infra/ssm.tf doesn't publish")

    deps = {d["module"]: set(d["outputs"]) for d in manifest.get("depends_on", [])}
    reads = [r for r in terraform_reads(infra) if r.module != module.name]
    for other, key in sorted({(r.module, r.key) for r in reads}):
        if key not in deps.get(other, set()):
            findings.append(f"{shown}: infra reads {other}/{key} but depends_on doesn't declare it")
        if other in manifests and key not in set(manifests[other].get("outputs", [])):
            findings.append(f"{shown}: infra reads {other}/{key}, which {other} doesn't publish")

    optional = {d["module"] for d in manifest.get("depends_on", []) if d.get("optional")}
    required = {d["module"] for d in manifest.get("depends_on", []) if not d.get("optional")}
    findings.extend(optional_fallback_findings(shown, reads, optional))
    findings.extend(required_precondition_findings(shown, infra, required))
    return findings


# --------------------------------------------------------------------------- participant data (design 2.3)
#
# Every careconnect.<key> literal in a module's src/**/*.py, infra/*.tf and
# flows/* (not lib/ or tests/) is a Genesys Cloud participant-data key, except
# the EventBridge sources below: the Source= / source = values modules 02, 06
# and 07 publish with (and 07, 09 and 10 match on). A tooling test checks that
# every source value in the modules is in this set.

PARTICIPANT_SCHEMA_PATH = REPO_ROOT / "scripts" / "schemas" / "participant_data.schema.json"
EVENT_SOURCES = {"careconnect.transcripts", "careconnect.followup", "careconnect.assist"}
# A key ends in a letter: "careconnect.triage_*" in a docstring isn't a key.
PARTICIPANT_KEY = re.compile(r"careconnect\.[a-z]+(?:_[a-z]+)*(?![a-z_*])")


def module_code_files(module: Path) -> list[Path]:
    """src/**/*.py, infra/*.tf and flows/* of one module, without lib/, tests/ or caches."""
    files = sorted((module / "src").rglob("*.py")) if (module / "src").is_dir() else []
    files = [f for f in files if "__pycache__" not in f.parts]
    files += sorted((module / "infra").glob("*.tf"))
    if (module / "flows").is_dir():
        files += sorted(f for f in (module / "flows").rglob("*") if f.is_file())
    return files


def participant_keys_in_code(module: Path) -> set[str]:
    keys: set[str] = set()
    for path in module_code_files(module):
        keys.update(PARTICIPANT_KEY.findall(path.read_text(encoding="utf-8", errors="replace")))
    return keys - EVENT_SOURCES


def participant_data_findings(manifests: dict[str, dict], modules_dir: Path,
                              schema_path: Path = PARTICIPANT_SCHEMA_PATH) -> list[str]:
    known = set(load_json(schema_path).get("properties", {}))
    findings: list[str] = []
    written = {k for m in manifests.values() for k in m.get("participant_data", {}).get("writes", [])}
    for name, manifest in sorted(manifests.items()):
        shown = rel(modules_dir / name / "module.yaml", modules_dir.parent)
        data = manifest.get("participant_data", {})
        declared = set(data.get("reads", [])) | set(data.get("writes", []))
        for key in sorted(declared - known):
            findings.append(f"{shown}: participant_data names '{key}', which "
                            f"{rel(schema_path, schema_path.parents[2])} doesn't declare")
        for key in sorted(set(data.get("reads", [])) - written):
            findings.append(f"{shown}: participant_data reads '{key}', but no module writes it")
        for key in sorted(participant_keys_in_code(modules_dir / name) - declared):
            findings.append(f"{shown}: the module's code uses participant-data key '{key}', "
                            "which participant_data doesn't declare under reads or writes")
    return findings


# --------------------------------------------------------------------------- try block (design 2.4)
#
# Every module has its try block, so REQUIRE_TRY is True (design Component 10).

REQUIRE_TRY = True


def try_set(module: str, manifests: dict[str, dict]) -> set[str]:
    """The module, its transitive required dependencies, and try.also_deploy with theirs."""
    seen: set[str] = set()
    todo = [module] + list(manifests.get(module, {}).get("try", {}).get("also_deploy", []))
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo.extend(d["module"] for d in manifests.get(name, {}).get("depends_on", []) if not d.get("optional"))
    return seen


def try_findings(manifests: dict[str, dict], modules_dir: Path, require: bool | None = None) -> list[str]:
    require = REQUIRE_TRY if require is None else require
    findings: list[str] = []
    for name, manifest in sorted(manifests.items()):
        shown = rel(modules_dir / name / "module.yaml", modules_dir.parent)
        block = manifest.get("try")
        if block is None:
            if require:
                findings.append(f"{shown}: missing the try block (modules/README.md Section 2)")
            continue
        driver = block.get("driver")
        if block.get("journey_only") and driver:
            findings.append(f"{shown}: try is journey_only but names a driver ('{driver}')")
        if driver:
            path = modules_dir / name / "src" / (driver.replace(".", "/") + ".py")
            if not path.exists():
                findings.append(f"{shown}: try.driver '{driver}' needs {rel(path, modules_dir.parent)}, which doesn't exist")
        elif require and not block.get("journey_only"):
            findings.append(f"{shown}: try needs a driver unless journey_only is true")
        for other in block.get("also_deploy", []):
            if other not in manifests:
                findings.append(f"{shown}: try.also_deploy module '{other}' does not exist")
        members = try_set(name, manifests)
        for other, values in sorted(block.get("dependency_params", {}).items()):
            if other not in members:
                findings.append(f"{shown}: try.dependency_params names '{other}', which isn't in the try set")
                continue
            params = set(manifests.get(other, {}).get("parameters", []))
            for key in sorted(set(values) - params):
                findings.append(f"{shown}: try.dependency_params sets '{key}', which {other} doesn't list in parameters")
        for other, values in sorted(block.get("dependency_outputs", {}).items()):
            if other not in members:
                findings.append(f"{shown}: try.dependency_outputs names '{other}', which isn't in the try set")
                continue
            if other not in block.get("dependency_params", {}):
                findings.append(f"{shown}: try.dependency_outputs names '{other}' without dependency_params "
                                "(the settings to re-apply it with)")
            published = set(manifests.get(other, {}).get("outputs", []))
            for key in sorted(set(values) - published):
                findings.append(f"{shown}: try.dependency_outputs reads '{key}', which {other} doesn't list in outputs")
    return findings


def main() -> int:
    return report(check(), "Module manifest problems:")


if __name__ == "__main__":
    sys.exit(main())
