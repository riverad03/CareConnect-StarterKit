#!/usr/bin/env python3
"""Scenario swap (eval E3): every scenario pack deploys with the same module code.

For every scenario pack under journey/ (a folder with pack.yaml):

1. Build every module's and connector's Terraform variables from params/example.yaml
   with scenario.pack set to that pack (scripts/params.py to_tfvars). A scenario
   input the pack doesn't provide is a finding.
2. Type-check the scenario-input variables with Terraform, offline: a temporary
   folder holds only those variable blocks (plus any variable their validations
   read) and the pack's values, and `terraform plan` checks types and
   validations. No provider, no state, no credentials. Then the module 08 data
   actions the pack's AVA wording needs (module 03's precondition, offline).
3. For each module whose variables differ from the baseline pack's
   (params/example.yaml's scenario.pack), run the module's tests with
   SCENARIO_TFVARS pointing at the alternate pack's variables. Such a module
   needs tests/test_scenario_values.py, which reads SCENARIO_TFVARS.
4. Scan module code for every pack's story_terms (pack.yaml): a story word in a
   quoted string in infra/, flows/, src/ or web/src/ belongs in the scenario pack.
   Genesys Cloud API paths ("/api/v2/...") and the API field names and values in
   PLATFORM_API_FIELDS ("callbackNumbers", "call,callback") are platform names
   and aren't scanned.

Any finding means the swap would need a change outside journey/.

Usage:
    uv run scripts/check_scenario_swap.py
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import REPO_ROOT, code_dirs, load_json, load_yaml, manifest_path, rel, report  # noqa: E402
from check_all import scrubbed_env  # noqa: E402
from params import SCHEMA_PATH, to_tfvars  # noqa: E402

JOURNEY_DIR = REPO_ROOT / "journey"
PARAMS_EXAMPLE = REPO_ROOT / "params" / "example.yaml"
PLACEHOLDER_ORG_ID = "00000000-0000-0000-0000-000000000000"  # careconnect:allow-hardcoded all-zero placeholder for the offline type check, never sent to Genesys
SCENARIO_TEST = "test_scenario_values.py"
MAX_TERRAFORM_LINES = 20
PLATFORM_API_PREFIX = "/api/v2/"   # Genesys Cloud API paths
# Genesys Cloud API field names and values that contain a pack's story word ("callback").
# Platform vocabulary, so a module may use them; list each one explicitly.
# "call,callback" is an Interaction Widget communicationTypeFilter value (module 09's stand-in queue).
PLATFORM_API_FIELDS = {"callbackNumbers", "callbackUserName", "callbacks", "call,callback"}
SKIP_PARTS = {".terraform", ".build", "lib", "node_modules", "tests", "__pycache__"}

# (module folder, tfvars JSON path) -> (passed, output)
TestRunner = Callable[[Path, Path], tuple[bool, str]]


@dataclass
class Result:
    findings: list[str] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- packs and variables

def packs(journey_dir: Path = JOURNEY_DIR) -> list[Path]:
    return sorted(p.parent for p in journey_dir.glob("*/pack.yaml"))


def params_for(pack: str, params_path: Path = PARAMS_EXAMPLE) -> dict:
    params = load_yaml(params_path) or {}
    params.setdefault("scenario", {})["pack"] = pack
    genesys = params.setdefault("genesys", {})
    if genesys.get("org_id") is None:
        genesys["org_id"] = PLACEHOLDER_ORG_ID   # module 08's variable needs a UUID; the check never calls Genesys
    return params


def variable_blocks(infra_dir: Path) -> dict[str, str]:
    """name -> text of each `variable "name" {` block, up to the first line that is exactly `}`."""
    blocks: dict[str, str] = {}
    for path in sorted(infra_dir.glob("*.tf")):
        lines = path.read_text(encoding="utf-8").splitlines()
        i = 0
        while i < len(lines):
            match = re.match(r'^variable "([A-Za-z0-9_]+)" \{', lines[i])
            if not match:
                i += 1
                continue
            end = i
            while end < len(lines) and lines[end] != "}":
                end += 1
            blocks[match.group(1)] = "\n".join(lines[i:end + 1]) + "\n"
            i = end + 1
    return blocks


def needed_variables(names: list[str], blocks: dict[str, str]) -> list[str]:
    """The named variables plus any variable their blocks read (var.x), transitively."""
    wanted, queue = [], [n for n in names if n in blocks]
    while queue:
        name = queue.pop(0)
        if name in wanted:
            continue
        wanted.append(name)
        queue += [v for v in re.findall(r"\bvar\.([A-Za-z0-9_]+)", blocks[name]) if v in blocks and v not in wanted]
    return wanted


def _terraform_errors(output: str) -> str:
    # Terraform quotes the offending tfvars line ("  1: {...}"); keep names and conditions, drop values.
    lines = [line for line in output.splitlines() if line.strip() and not re.match(r"^\s*\d+:", line)]
    return "\n".join(lines[:MAX_TERRAFORM_LINES])


def type_check(module: Path, inputs: list[str], tfvars: dict) -> list[str]:
    """Run `terraform plan` over the scenario-input variable blocks only. Returns error text, or [] when fine."""
    infra = module / "infra"
    if not infra.is_dir():
        return []
    blocks = variable_blocks(infra)
    missing = [n for n in inputs if n not in blocks]
    problems = [f"scenario input '{n}' has no variable block in infra/" for n in missing]
    names = needed_variables(inputs, blocks)
    if not names:
        return problems
    with tempfile.TemporaryDirectory(prefix="cc_e3_") as tmp:
        folder = Path(tmp)
        (folder / "variables.tf").write_text("\n".join(blocks[n] for n in names), encoding="utf-8")
        values = {n: tfvars[n] for n in names if n in tfvars}
        (folder / "e3.auto.tfvars.json").write_text(json.dumps(values, indent=2), encoding="utf-8")
        env = {**scrubbed_env(), "CHECKPOINT_DISABLE": "1", "TF_IN_AUTOMATION": "1"}
        result = subprocess.run(["terraform", "plan", "-input=false", "-lock=false", "-no-color"],
                                cwd=folder, capture_output=True, text=True, check=False, env=env)
        if result.returncode != 0:
            problems.append("terraform rejects the variables:\n" + _terraform_errors(result.stdout + result.stderr))
    return problems


def run_module_tests(module: Path, tfvars_file: Path) -> tuple[bool, str]:
    """The module's tests in its own pinned environment, as check_all's module tests run them."""
    env = {**scrubbed_env(), "SCENARIO_TFVARS": str(tfvars_file)}
    result = subprocess.run(
        ["uv", "run", "--no-project", "--quiet", "--python", "3.12", "--with-requirements", "tests/requirements.txt",
         "pytest", "tests", "-q", "-p", "no:cacheprovider"],
        cwd=module, capture_output=True, text=True, check=False, env=env)
    return result.returncode == 0, (result.stdout + result.stderr).strip()


# --------------------------------------------------------------------------- module 03 needs module 08's data actions
#
# Offline stand-in for module 03's precondition "Module 08 has no data action for ...":
# the EHR tools the pack words for the AVA must be operations module 08 creates data
# actions for with the same pack. Both lists are read from the modules' main.tf.

EHR_MODULE = "08-ehr-data"
AVA_MODULE = "03-agentic-self-service"


def data_action_operations(main_tf: str, tfvars: dict) -> tuple[set[str], list[str]]:
    """Module 08's read_operations + write_operations for these variables, and any line this can't read."""
    operations, unread = set(), []
    for local in ("read_operations", "write_operations"):
        match = re.search(rf"^  {local} = concat\(\n(.*?)\n  \)", main_tf, re.S | re.M)
        if not match:
            unread.append(f"{local} not found in infra/main.tf")
            continue
        for line in match.group(1).splitlines():
            line = line.strip().rstrip(",")
            always = re.fullmatch(r"\[(.*)\]", line)
            optional = re.fullmatch(r"var\.([a-z_]+) == null \? \[\] : \[(.*)\]", line)
            if always:
                operations |= set(re.findall(r'"([a-z_]+)"', always.group(1)))
            elif optional:
                if tfvars.get(optional.group(1)) is not None:
                    operations |= set(re.findall(r'"([a-z_]+)"', optional.group(2)))
            elif line:
                unread.append(f"can't read '{line}' in {local}")
    return operations, unread


def ava_ehr_tools(main_tf: str) -> set[str]:
    match = re.search(r"ehr_tools = \[(.*?)\]", main_tf, re.S)
    return set(re.findall(r'"([a-z_]+)"', match.group(1))) if match else set()


def wiring_findings(pack: str, folders: list[Path], tfvars: dict[str, dict[str, dict]]) -> list[str]:
    by_name = {m.name: m for m in folders}
    ehr, ava = by_name.get(EHR_MODULE), by_name.get(AVA_MODULE)
    ehr_vars, ava_vars = tfvars.get(EHR_MODULE, {}).get(pack), tfvars.get(AVA_MODULE, {}).get(pack)
    if not (ehr and ava and ehr_vars is not None and ava_vars is not None and "ava_spec" in ava_vars):
        return []
    operations, unread = data_action_operations((ehr / "infra" / "main.tf").read_text(encoding="utf-8"), ehr_vars)
    findings = [f"module {EHR_MODULE}: {problem}" for problem in unread]
    worded = set((ava_vars["ava_spec"].get("tools") or {})) & ava_ehr_tools((ava / "infra" / "main.tf").read_text(encoding="utf-8"))
    for tool in sorted(worded - operations):
        findings.append(f"module {EHR_MODULE}, pack {pack}: no data action for {tool}, which module {AVA_MODULE}'s "
                        "AVA wording (ava_spec.tools) needs; configure it in the pack's step 2")
    return findings


# --------------------------------------------------------------------------- story terms

def _quoted(text: str, comment_prefixes: tuple[str, ...]) -> list[str]:
    strings = []
    for line in text.splitlines():
        if line.lstrip().startswith(comment_prefixes):
            continue
        strings += re.findall(r'"((?:[^"\\\n]|\\.)*)"', line)
    return strings


def _python_strings(text: str) -> list[str]:
    tree = ast.parse(text)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstrings.add(id(first.value))
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings]


def _script_strings(text: str) -> list[str]:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    strings = []
    for line in text.splitlines():
        line = re.sub(r"^\s*//.*$", "", line)
        strings += [a or b or c for a, b, c in re.findall(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'|`([^`]*)`', line)]
    return strings


def code_strings(module: Path):
    """(path, string literal) for the module's code: infra, flow templates, Python source, web app source."""
    def files(folder: str, suffixes: tuple[str, ...]):
        root = module / folder
        if not root.is_dir():
            return
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix in suffixes and not SKIP_PARTS & set(path.relative_to(module).parts):
                yield path

    for path in files("infra", (".tf",)):
        yield from ((path, s) for s in _quoted(path.read_text(encoding="utf-8"), ("#", "//")))
    for path in files("flows", (".tftpl",)):
        yield from ((path, s) for s in _quoted(path.read_text(encoding="utf-8"), ("#", "//")))
    for path in files("src", (".py",)):
        yield from ((path, s) for s in _python_strings(path.read_text(encoding="utf-8")))
    for path in files("web/src", (".ts", ".tsx")):
        yield from ((path, s) for s in _script_strings(path.read_text(encoding="utf-8")))


def story_term_findings(module: Path, terms: list[str]) -> list[str]:
    findings = []
    seen = set()
    for path, text in code_strings(module):
        if text.startswith(PLATFORM_API_PREFIX) or text in PLATFORM_API_FIELDS:
            continue   # Genesys Cloud API paths and field names (".../callbacks", "callbackNumbers") aren't story text
        lowered = text.casefold()
        for term in terms:
            key = (path, term)
            if term.casefold() in lowered and key not in seen:
                seen.add(key)
                findings.append(f"module {module.name}: story term \"{term}\" in {rel(path, module)} "
                                "(belongs in the scenario pack)")
    return findings


# --------------------------------------------------------------------------- the check

def check(journey_dir: Path = JOURNEY_DIR, folders: Optional[list[Path]] = None, params_path: Path = PARAMS_EXAMPLE,
          baseline: Optional[str] = None, runner: Optional[TestRunner] = run_module_tests,
          use_terraform: Optional[bool] = None) -> Result:
    result = Result()
    pack_dirs = packs(journey_dir)
    if not pack_dirs:
        result.findings.append(f"no scenario packs (pack.yaml) under {rel(journey_dir)}")
        return result
    names = [p.name for p in pack_dirs]
    baseline = baseline or (load_yaml(params_path) or {}).get("scenario", {}).get("pack")
    if baseline not in names:
        result.findings.append(f"baseline pack '{baseline}' (params example scenario.pack) not found under journey/")
        return result
    folders = code_dirs() if folders is None else folders
    schema = load_json(SCHEMA_PATH)
    if use_terraform is None:
        use_terraform = shutil.which("terraform") is not None
    if not use_terraform:
        result.summary.append("note: terraform not found, variable types not checked")

    # 1. Variables per module and pack.
    tfvars: dict[str, dict[str, dict]] = {}
    for module in folders:
        manifest = load_yaml(manifest_path(module)) or {}
        inputs = list((manifest.get("scenario_inputs") or {}).keys())
        for pack in names:
            try:
                values = to_tfvars(params_for(pack, params_path), module, schema=schema, journey_dir=journey_dir)
            except (KeyError, FileNotFoundError) as exc:
                message = exc.args[0] if exc.args else str(exc)
                result.findings.append(f"module {module.name}, pack {pack}: {message}")
                continue
            tfvars.setdefault(module.name, {})[pack] = values
            # 2. Offline type check of the scenario inputs.
            if use_terraform and inputs:
                for problem in type_check(module, inputs, values):
                    result.findings.append(f"module {module.name}, pack {pack}: {problem}".replace("\n", "\n    "))
    for pack in names:
        result.findings.extend(wiring_findings(pack, folders, tfvars))

    # 3. Module tests against each alternate pack's variables.
    by_name = {m.name: m for m in folders}
    with tempfile.TemporaryDirectory(prefix="cc_e3_tfvars_") as tmp:
        for pack in names:
            if pack == baseline:
                checked = sum(1 for m in folders if pack in tfvars.get(m.name, {}))
                result.summary.append(f"pack {pack} (baseline): {checked} module(s) checked")
                continue
            differ, ran = [], 0
            for name, per_pack in tfvars.items():
                if pack not in per_pack or baseline not in per_pack or per_pack[pack] == per_pack[baseline]:
                    continue
                differ.append(name)
                module = by_name[name]
                if not (module / "tests" / SCENARIO_TEST).is_file():
                    result.findings.append(f"module {name}: inputs differ for pack {pack}, but tests/{SCENARIO_TEST} "
                                           "is missing (it must read SCENARIO_TFVARS)")
                    continue
                if runner is None:
                    continue
                values_file = Path(tmp) / f"{pack}.{name}.auto.tfvars.json"
                values_file.write_text(json.dumps(per_pack[pack], indent=2, sort_keys=True), encoding="utf-8")
                ok, output = runner(module, values_file)
                ran += 1
                if not ok:
                    tail = "\n".join(output.splitlines()[-40:])
                    result.findings.append(f"module {name}: tests fail with pack {pack}'s variables\n{tail}"
                                           .replace("\n", "\n    "))
            checked = sum(1 for m in folders if pack in tfvars.get(m.name, {}))
            result.summary.append(f"pack {pack}: {checked} module(s) checked; inputs differ from {baseline} in "
                                  f"{', '.join(sorted(differ)) or 'none'}; module tests run: {ran}")

    # 4. Story terms of every pack, in every module's code.
    terms = sorted({t for p in pack_dirs for t in (load_yaml(p / "pack.yaml") or {}).get("story_terms") or []})
    for module in folders:
        result.findings.extend(story_term_findings(module, terms))
    result.summary.append(f"story terms checked in module code: {', '.join(terms) or 'none'}")
    return result


def main() -> int:
    outcome = check()
    for line in outcome.summary:
        print(line)
    status = report(outcome.findings, "Scenario swap (E3): these would need a change outside journey/")
    if status == 0:
        print("Scenario swap (E3): every pack builds, type-checks and passes the affected module tests")
    return status


if __name__ == "__main__":
    os.environ.pop("SCENARIO_TFVARS", None)
    sys.exit(main())
