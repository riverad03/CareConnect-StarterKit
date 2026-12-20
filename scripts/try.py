#!/usr/bin/env python3
"""Deploy one module's try set (the modules it needs, and nothing else), then print its driver command.
Usage:
    uv run scripts/try.py <NN-name> --params params/<d>.yaml [--plan] [--yes-to NN,...]
The try set is the module's required dependencies (transitively), plus the
modules in its manifest's try.also_deploy, in the RUNBOOK's deploy order
(12, 08, 04, 03, 01, 02, 05, 06, 07, 09, 10, 11). A module that already
published outputs under /careconnect/<d>/<NN-name>/ in SSM is skipped.
For each module left, it runs what RUNBOOK Section 5 runs: params.py
to-tfvars, the pre-apply build (04 builds its agent package, 09 builds its
app with Node 22), terraform init and apply, and the post-apply step (12
stores the Genesys OAuth client from GENESYSCLOUD_* in its secret, 08 loads
the synthetic patients). It asks "apply <module>? [y/N]" before each module,
and Terraform asks again before it changes anything. It never destroys.
Order of checks: the parameters file is validated first; then any parameter
a dependency needs for this try set (try.dependency_params) must be in the
file, or it stops and prints the YAML to add; then a dependency already
deployed must have published what the try set needs (try.dependency_outputs,
for example 03 needs 08's write_operations_enabled "true"), or it stops and
prints the settings and the re-apply commands; then GENESYSCLOUD_* must be set
(source scripts/genesys_env.sh, or export them for a new org).
For 03, 04 and 08 it writes the driver's input from the scenario pack into
the module's git-ignored .build/ folder (03: try-script.json, the guest's
lines; 04 and 08: try-verify.json, the persona's verification answers) and
prints only the path.
--plan prints the try set, the settings it would stop on and the commands,
and runs nothing. It works without AWS credentials: then it says it skipped
the SSM check and lists every module.
Exit codes: 0 = done (or planned), 1 = stopped (a "no", a missing setting,
a failed command), 2 = usage.
"""
from __future__ import annotations
import argparse
import json
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import EXIT_FINDINGS, EXIT_OK, MODULES_DIR, REPO_ROOT, fail_usage, load_json, load_yaml, rel  # noqa: E402
import params as params_tool  # noqa: E402
# RUNBOOK Section 5: 12 and 08 (the foundation), 04 before 03, 03 before 01, then the rest.
DEPLOY_ORDER = ["12", "08", "04", "03", "01", "02", "05", "06", "07", "09", "10", "11"]
GENESYS_ENV = ("GENESYSCLOUD_OAUTHCLIENT_ID", "GENESYSCLOUD_OAUTHCLIENT_SECRET", "GENESYSCLOUD_REGION")
# Drivers that take the Genesys Cloud region.
GENESYS_REGION_DRIVERS = {"01", "03", "09"}
# Driver inputs written from the scenario pack: module number -> (file, driver option).
INPUT_FILES = {"03": ("try-script.json", "--script"), "04": ("try-verify.json", "--verify-file"),
               "08": ("try-verify.json", "--verify-file")}
@dataclass
class Step:
    argv: list[str]
    cwd: Path = REPO_ROOT
    env: dict[str, str] = field(default_factory=dict)
    def show(self) -> str:
        env = " ".join(f"{k}={v}" for k, v in self.env.items() if k != "PATH")
        line = " ".join(shlex.quote(a) for a in self.argv)
        line = f"{env} {line}" if env else line
        where = rel(self.cwd)
        return line if self.cwd == REPO_ROOT else f"(cd {where} && {line})"
# --------------------------------------------------------------------------- try set (pure)
def load_manifests(modules_dir: Path = MODULES_DIR) -> dict[str, dict]:
    out = {}
    for folder in sorted(modules_dir.iterdir()):
        if folder.is_dir() and (folder / "module.yaml").exists():
            out[folder.name] = load_yaml(folder / "module.yaml") or {}
    return out
def _order(name: str) -> int:
    return DEPLOY_ORDER.index(name[:2]) if name[:2] in DEPLOY_ORDER else len(DEPLOY_ORDER)
def try_set(module: str, manifests: dict[str, dict]) -> list[str]:
    """The module, its required dependencies (transitively) and try.also_deploy (with theirs), in deploy order."""
    found: set[str] = set()
    def add(name: str) -> None:
        if name in found:
            return
        if name not in manifests:
            raise KeyError(f"module '{name}' not found under modules/")
        found.add(name)
        for dep in manifests[name].get("depends_on") or []:
            if not dep.get("optional"):
                add(dep["module"])
    add(module)
    for extra in (manifests[module].get("try") or {}).get("also_deploy") or []:
        add(extra)
    return sorted(found, key=_order)
def missing_dependency_params(module: str, params: dict, manifests: dict[str, dict],
                              to_apply: Optional[list[str]] = None) -> dict[str, dict[str, Any]]:
    """{dependency: {dotted parameter: wanted value}} that the parameters file (with schema defaults) doesn't have.
    Only dependencies that will be applied count: one already deployed keeps the mode it was deployed in."""
    resolved = params_tool.apply_defaults(load_json(params_tool.SCHEMA_PATH), params)
    wanted = (manifests[module].get("try") or {}).get("dependency_params") or {}
    missing: dict[str, dict[str, Any]] = {}
    for dep, settings in wanted.items():
        if to_apply is not None and dep not in to_apply:
            continue
        for dotted, value in settings.items():
            found, current = params_tool.get_path(resolved, dotted)
            if not found or current != value:
                missing.setdefault(dep, {})[dotted] = value
    return missing
def mismatched_dependency_outputs(module: str, manifests: dict[str, dict], deployed_deps: list[str],
                                  read: Callable[[str, str], Optional[str]]) -> dict[str, list[str]]:
    """{dependency: [output names]} for already-deployed dependencies whose published output differs from
    try.dependency_outputs. `read(dependency, output)` returns the SSM value, or None when it isn't there."""
    wanted = (manifests[module].get("try") or {}).get("dependency_outputs") or {}
    found: dict[str, list[str]] = {}
    for dep, values in wanted.items():
        if dep not in deployed_deps:
            continue
        for output, value in values.items():
            if read(dep, output) != value:
                found.setdefault(dep, []).append(output)
    return found
def read_output(session, deployment: str, module: str, output: str) -> Optional[str]:
    """One published output (/careconnect/<d>/<module>/<output>), or None when it isn't there."""
    ssm = session.client("ssm")
    try:
        return ssm.get_parameter(Name=f"/careconnect/{deployment}/{module}/{output}")["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        return None
def yaml_to_add(missing: dict[str, dict[str, Any]]) -> str:
    """The settings as the nested YAML to put in the parameters file."""
    nested: dict[str, Any] = {}
    for settings in missing.values():
        for dotted, value in settings.items():
            node = nested
            *parents, leaf = dotted.split(".")
            for part in parents:
                node = node.setdefault(part, {})
            node[leaf] = value
    return yaml.safe_dump(nested, default_flow_style=False, sort_keys=True).rstrip()
def commands(module: str, params_path: Path, params: dict) -> list[Step]:
    """What RUNBOOK Section 5 runs for one module, in order."""
    infra = f"modules/{module}/infra"
    module_dir = MODULES_DIR / module
    steps = [Step(["uv", "run", "scripts/params.py", "to-tfvars", str(params_path), "--module", module])]
    number = module[:2]
    # The evidence investigation is on by default (params/schema.json); with it on, module 04 also needs the investigator's
    # package before apply and the pack's synthetic documents after it (RUNBOOK 5.3.1).
    investigation = number == "04" and (params.get("investigation") or {}).get("enabled", True)
    if number == "04":
        steps.append(Step(["uv", "run", "--python", "3.12", "python", "src/build_agent.py"], cwd=module_dir))
    if investigation:
        steps.append(Step(["uv", "run", "--python", "3.12", "python", "src/build_agent.py", "--investigator"], cwd=module_dir))
    if number == "09":
        steps.append(Step(["npm", "ci"], cwd=module_dir / "web"))
        steps.append(Step(["npm", "run", "build"], cwd=module_dir / "web"))
    steps.append(Step(["terraform", f"-chdir={infra}", "init"]))
    steps.append(Step(["terraform", f"-chdir={infra}", "apply"]))
    if number == "12":
        steps.append(Step(["uv", "run", "python", "-m", "governance.set_secret",
                           "--secret-name", params["genesys"]["oauth_secret_name"],
                           "--region", params["aws"]["region"], "--from-env",
                           "--verify-region", params["genesys"]["region"]],
                          cwd=module_dir, env={"PYTHONPATH": "src:lib"}))
    if number == "08":
        steps.append(Step(["uv", "run", "scripts/load_ehr.py", str(params_path)]))
    if investigation:
        steps.append(Step(["uv", "run", "scripts/load_documents.py", str(params_path)]))
    return steps
def driver_command(module: str, manifest: dict, params: dict) -> Optional[Step]:
    driver = (manifest.get("try") or {}).get("driver")
    if not driver:
        return None
    argv = ["uv", "run", "--no-project", "--python", "3.12", "--with-requirements", "tests/requirements.txt",
            "python", "-m", driver, "--deployment", params["deployment"]["name"], "--region", params["aws"]["region"]]
    if module[:2] in GENESYS_REGION_DRIVERS:
        argv += ["--genesys-region", params["genesys"]["region"]]
    if module[:2] in INPUT_FILES:
        name, option = INPUT_FILES[module[:2]]
        argv += [option, f".build/{name}"]
    return Step(argv, cwd=MODULES_DIR / module, env={"PYTHONPATH": "src:lib"})
# --------------------------------------------------------------------------- driver inputs (from the pack)
def _verification(pack_dir: Path) -> dict[str, str]:
    """The persona's verification answers for the factors step 1 asks: primary, then disambiguation
    when the pack has a duplicate_match record (so the front door asks for it)."""
    organization = load_yaml(pack_dir / "organization.yaml") or {}
    step1 = load_yaml(pack_dir / "steps" / "1-front-door.yaml") or {}
    answers = (organization.get("persona") or {}).get("demo_verification") or {}
    verification = step1.get("verification") or {}
    factors = list(verification.get("primary_factors") or [])
    if organization.get("duplicate_match"):
        factors += list(verification.get("disambiguation_factors") or [])
    missing = [f for f in factors if not answers.get(f)]
    if missing:
        raise KeyError(f"organization.yaml persona.demo_verification has no answer for {missing}")
    return {f: str(answers[f]) for f in factors}
def _opening(pack_dir: Path) -> str:
    """The first sample of the first intent the AVA serves (as messaging_evals.e10_opening)."""
    step1 = load_yaml(pack_dir / "steps" / "1-front-door.yaml") or {}
    step2 = load_yaml(pack_dir / "steps" / "2-self-service.yaml") or {}
    samples = {i["id"]: i.get("samples") or [] for i in step1.get("intents") or []}
    first = ((step2.get("self_service") or {}).get("intents") or [None])[0]
    if not samples.get(first):
        raise KeyError("steps/1-front-door.yaml has no sample for step 2's first self-service intent")
    return samples[first][0]
def input_content(module: str, pack_dir: Path) -> Any:
    """03: the guest's lines (the request, the verification answers, the request again for the AVA,
    as in the demo script); 04 and 08: module 08's verify_patient input."""
    answers = _verification(pack_dir)
    if module[:2] == "03":
        opening = _opening(pack_dir)
        return [opening, *answers.values(), opening]
    return answers
def write_inputs(module: str, pack_dir: Path, modules_dir: Path = MODULES_DIR) -> Optional[Path]:
    """Write the driver's input into the module's git-ignored .build/; returns the path (never the content)."""
    if module[:2] not in INPUT_FILES:
        return None
    path = modules_dir / module / ".build" / INPUT_FILES[module[:2]][0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(input_content(module, pack_dir), indent=2) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path
# --------------------------------------------------------------------------- AWS
def deployed(session, deployment: str, module: str) -> bool:
    """True if the module published any output under /careconnect/<d>/<module>/."""
    page = session.client("ssm").get_parameters_by_path(Path=f"/careconnect/{deployment}/{module}", MaxResults=1)
    return bool(page.get("Parameters"))
def _session(region: str):
    import boto3
    return boto3.session.Session(region_name=region)
# --------------------------------------------------------------------------- CLI
def run(args, session=None, runner: Callable[..., int] | None = None, ask: Callable[[str], str] = input,
        out: Callable[[str], None] = print, env: Optional[dict[str, str]] = None,
        manifests: Optional[dict[str, dict]] = None) -> int:
    env = dict(os.environ) if env is None else env
    manifests = manifests if manifests is not None else load_manifests()
    if args.module not in manifests:
        return fail_usage(f"unknown module '{args.module}' (use the folder name, for example 07-agent-assist)")
    # 1. The parameters file.
    if not args.params.exists():
        return fail_usage(f"{args.params} not found")
    try:
        params = load_yaml(args.params)
    except Exception as exc:  # noqa: BLE001 - report YAML errors without their content
        return fail_usage(f"{args.params} is not valid YAML ({type(exc).__name__})")
    findings = params_tool.validate(params)
    if findings:
        out(f"{args.params}: invalid parameters")
        for finding in findings:
            out(f"  {finding}")
        return EXIT_FINDINGS
    resolved = params_tool.apply_defaults(load_json(params_tool.SCHEMA_PATH), params)
    deployment, region = resolved["deployment"]["name"], resolved["aws"]["region"]
    # 2. The try set, minus what's deployed.
    modules = try_set(args.module, manifests)
    out(f"try set for {args.module}: {', '.join(modules)}")
    to_apply = list(modules)
    try:
        session = session or _session(region)
        to_apply = [m for m in modules if not deployed(session, deployment, m)]
        for m in modules:
            if m not in to_apply:
                out(f"  {m}: already deployed for '{deployment}' (outputs in SSM), skipped")
    except Exception as exc:  # noqa: BLE001 - no credentials, no network: report the kind only
        if not args.plan:
            out(f"couldn't check which modules are deployed ({type(exc).__name__}); sign in to AWS for "
                f"Region {region} and run again")
            return EXIT_FINDINGS
        out(f"  skipped the SSM check ({type(exc).__name__}: no AWS credentials?): listing every module")
    # 3. Settings a dependency needs for this try set.
    missing = missing_dependency_params(args.module, params, manifests, to_apply)
    if missing:
        needs = "; ".join(f"{dep} needs {', '.join(f'{k}: {json.dumps(v)}' for k, v in s.items())}"
                          for dep, s in missing.items())
        out(f"{needs}. Add this to {args.params}:")
        for line in yaml_to_add(missing).splitlines():
            out(f"    {line}")
        if not args.plan:
            return EXIT_FINDINGS
    # 3b. A dependency deployed earlier (the foundation, usually) keeps its settings: check what it published.
    skipped = [m for m in modules if m not in to_apply]
    try:
        mismatched = mismatched_dependency_outputs(
            args.module, manifests, skipped, lambda dep, output: read_output(session, deployment, dep, output))
    except Exception as exc:  # noqa: BLE001 - report the kind only
        if not args.plan:
            out(f"couldn't read the deployed modules' outputs ({type(exc).__name__}); sign in to AWS and run again")
            return EXIT_FINDINGS
        mismatched = {}
    if mismatched:
        wanted = (manifests[args.module].get("try") or {}).get("dependency_params") or {}
        for dep, names in mismatched.items():
            settings = {dep: wanted.get(dep, {})}
            out(f"{dep} is deployed for '{deployment}' without the settings {args.module} needs "
                f"(output {', '.join(names)}). Re-apply it with these settings in {args.params}:")
            for line in yaml_to_add(settings).splitlines():
                out(f"    {line}")
            for step in commands(dep, args.params, resolved):
                if "to-tfvars" in step.argv or step.argv[0] == "terraform":   # the re-apply, not the builds or loads
                    out(f"    {step.show()}")
            out("  then run scripts/try.py again")
        if not args.plan:
            return EXIT_FINDINGS
    # 4. Genesys Cloud credentials for the Genesys provider.
    unset = [v for v in GENESYS_ENV if not env.get(v)]
    if unset and to_apply:
        hint = (f"source scripts/genesys_env.sh {resolved['genesys']['oauth_secret_name']} "
                f"{resolved['genesys']['region']}   # or export {', '.join(GENESYS_ENV)} for a new org")
        if not args.plan:
            out(f"{', '.join(unset)} not set. Load the Genesys Cloud credentials first:\n    {hint}")
            return EXIT_FINDINGS
        out(f"  (before a real run: {hint})")
    pack_dir = REPO_ROOT / "journey" / resolved["scenario"]["pack"]
    driver = driver_command(args.module, manifests[args.module], resolved)
    if args.plan:
        for m in to_apply:
            out(f"{m}:")
            for step in commands(m, args.params, resolved):
                out(f"    {step.show()}")
        if args.module[:2] in INPUT_FILES:
            name = INPUT_FILES[args.module[:2]][0]
            out(f"would write modules/{args.module}/.build/{name} from journey/{resolved['scenario']['pack']}")
        _print_driver(args.module, driver, out)
        out("plan only: nothing was run")
        return EXIT_OK
    # 5. Apply, one module at a time, after a yes.
    runner = runner or _run
    yes_to = {y.strip()[:2] for y in (args.yes_to or "").split(",") if y.strip()}
    for m in to_apply:
        if m[:2] not in yes_to:
            answer = ask(f"apply {m}? [y/N] ").strip().lower()
            if answer not in ("y", "yes"):
                out(f"stopped before {m}: nothing more applied")
                return EXIT_FINDINGS
        for step in commands(m, args.params, resolved):
            out(f"$ {step.show()}")
            code = runner(step)
            if code != 0:
                out(f"{m}: command failed (exit {code}); fix it and run scripts/try.py again "
                    "(deployed modules are skipped)")
                return EXIT_FINDINGS
    path = write_inputs(args.module, pack_dir)
    if path:
        out(f"wrote {rel(path)} from the scenario pack (git-ignored; synthetic answers, not printed)")
    _print_driver(args.module, driver, out)
    return EXIT_OK
def _print_driver(module: str, driver: Optional[Step], out: Callable[[str], None]) -> None:
    if driver is None:
        out(f"{module} is journey-only: no driver. Try it with the live path in its README ('Try it').")
    else:
        out(f"then send sample input:\n    {driver.show()}")
def _run(step: Step) -> int:
    env = dict(os.environ)
    env.update(step.env)
    if step.cwd.name == "web":
        from check_all import node22_bin  # noqa: PLC0415 - only for module 09's build
        node = node22_bin()
        if node is None:
            print("module 09's app build needs Node 22 (node --version); install it and run again")
            return 1
        env["PATH"] = f"{node}{os.pathsep}{env.get('PATH', '')}"
    return subprocess.run(step.argv, cwd=step.cwd, env=env, check=False).returncode
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("module", help="module folder name, for example 07-agent-assist")
    parser.add_argument("--params", type=Path, required=True, help="parameters file, for example params/<d>.yaml")
    parser.add_argument("--plan", action="store_true", help="print the try set and the commands; run nothing")
    parser.add_argument("--yes-to", help="comma-separated modules to apply without asking (for example 12,08)")
    args = parser.parse_args(argv)
    return run(args)
if __name__ == "__main__":
    sys.exit(main())
