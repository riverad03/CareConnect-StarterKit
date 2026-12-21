#!/usr/bin/env python3
"""Validate CareConnect parameters files and turn them into Terraform variables.

Usage:
    uv run scripts/params.py validate <params.yaml>
    uv run scripts/params.py to-tfvars <params.yaml> --module <NN-name>

validate
    Checks the file against params/schema.json, rejects anything that looks
    like a secret value, and rejects adapter paths, EHR backends or connectors
    that aren't built yet (params/capabilities.yaml).

to-tfvars
    Writes modules/<NN-name>/infra/careconnect.auto.tfvars.json containing only
    the parameters listed under "parameters:" in that module's module.yaml,
    flattened to Terraform variable names (aws.region -> aws_region). Null
    values are left out so the module's own Terraform defaults apply.

Modules never read the parameters format. A builder who copies one module can
write terraform.tfvars by hand instead.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (  # noqa: E402
    EXIT_OK,
    EXIT_USAGE,
    MODULES_DIR,
    REPO_ROOT,
    fail_usage,
    load_json,
    load_yaml,
    report,
)

SCHEMA_PATH = REPO_ROOT / "params" / "schema.json"
CAPABILITIES_PATH = REPO_ROOT / "params" / "capabilities.yaml"
TFVARS_NAME = "careconnect.auto.tfvars.json"

# Values that must never appear in a parameters file. Secrets belong in
# AWS Secrets Manager and are referenced by name.
SECRET_VALUE_PATTERNS = [
    re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(ghp|gho|github_pat)_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
]


# --------------------------------------------------------------------------- helpers

def apply_defaults(schema: dict, data: Any, root: dict | None = None) -> Any:
    """Fill in "default" values from the schema for missing object properties."""
    root = root or schema
    if "$ref" in schema:
        schema = _resolve_ref(root, schema["$ref"])
    if not isinstance(data, dict) or schema.get("type") != "object":
        return data
    result = dict(data)
    for name, prop in schema.get("properties", {}).items():
        prop_schema = _resolve_ref(root, prop["$ref"]) if "$ref" in prop else prop
        if name not in result and "default" in prop_schema:
            result[name] = copy.deepcopy(prop_schema["default"])
        if name in result:
            result[name] = apply_defaults(prop_schema, result[name], root)
    return result


def _resolve_ref(root: dict, ref: str) -> dict:
    node: Any = root
    for part in ref.lstrip("#/").split("/"):
        node = node[part]
    return node


def _walk_strings(data: Any, path: str = ""):
    if isinstance(data, dict):
        for key, value in data.items():
            yield from _walk_strings(value, f"{path}.{key}" if path else str(key))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            yield from _walk_strings(value, f"{path}[{index}]")
    elif isinstance(data, str):
        yield path, data


def flatten(data: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten nested dicts to Terraform-style names: {"aws": {"region": x}} -> {"aws_region": x}."""
    if not isinstance(data, dict):
        return {prefix: data}
    flat: dict[str, Any] = {}
    for key, value in data.items():
        name = f"{prefix}_{key}" if prefix else key
        flat.update(flatten(value, name))
    return flat


def get_path(data: dict, dotted: str) -> tuple[bool, Any]:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False, None
        node = node[part]
    return True, node


# --------------------------------------------------------------------------- validation

def validate(params: Any, schema: dict | None = None, capabilities: dict | None = None) -> list[str]:
    """Return a list of findings. Messages name field paths, never secret values."""
    schema = schema if schema is not None else load_json(SCHEMA_PATH)
    capabilities = capabilities if capabilities is not None else load_yaml(CAPABILITIES_PATH)
    findings: list[str] = []

    if not isinstance(params, dict):
        return ["(root): parameters file must be a mapping"]

    # 1. Secret values (checked first and reported without the value).
    for path, value in _walk_strings(params):
        if any(p.search(value) for p in SECRET_VALUE_PATTERNS):
            findings.append(
                f"{path}: looks like a secret value. Store it in AWS Secrets Manager "
                "and reference it by name (a *_secret_name field)"
            )

    # 2. Schema. Error messages from jsonschema can include the offending value,
    #    so for pattern/enum errors we print our own message instead.
    validator = Draft202012Validator(schema)
    for error in sorted(validator.iter_errors(params), key=lambda e: list(e.absolute_path)):
        path = ".".join(str(p) for p in error.absolute_path) or "(root)"
        if error.validator in ("pattern", "enum", "type"):
            detail = {
                "pattern": "value doesn't match the required format",
                "enum": f"must be one of {error.validator_value}",
                "type": f"must be of type {error.validator_value}",
            }[error.validator]
            findings.append(f"{path}: {detail}")
        elif error.validator == "additionalProperties":
            findings.append(f"{path}: {error.message}")
        else:
            findings.append(f"{path}: {error.message}")

    if findings:
        return findings

    # 3. Built paths only.
    resolved = apply_defaults(schema, params)
    for flag, spec in capabilities.get("adapters", {}).items():
        chosen = resolved.get("adapters", {}).get(flag)
        if chosen is not None and chosen not in spec.get("built", []):
            findings.append(
                f"adapters.{flag}: '{chosen}' is not available in v1. "
                f"Use the GA path '{spec.get('ga_path')}' (see params/capabilities.yaml)"
            )

    backend = resolved.get("ehr", {}).get("backend")
    built_backends = capabilities.get("ehr_backends", {}).get("built", [])
    if backend not in built_backends:
        findings.append(f"ehr.backend: '{backend}' is not available yet. Built backends: {built_backends}")

    source = resolved.get("insights", {}).get("source")
    built_sources = capabilities.get("insights_sources", {}).get("built", [])
    if source is not None and source not in built_sources:
        findings.append(f"insights.source: '{source}' is not built yet (needs the org's Lakehouse data extraction "
                        f"product). Built sources: {built_sources}")
    built_connectors = capabilities.get("connectors", {}).get("built", [])
    for name, conf in resolved.get("connectors", {}).items():
        if isinstance(conf, dict) and conf.get("enabled") and name not in built_connectors:
            findings.append(f"connectors.{name}.enabled: connector '{name}' is not available yet")
    external = resolved.get("connectors", {}).get("external_fhir", {})
    if backend == "external_fhir" and not (external.get("enabled") and external.get("base_url")):
        findings.append("ehr.backend: external_fhir needs connectors.external_fhir.enabled: true and a base_url")
    if backend != "external_fhir" and external.get("base_url"):
        findings.append("connectors.external_fhir.base_url: set, but ehr.backend isn't external_fhir")
    investigation = resolved.get("investigation", {})
    if not investigation.get("enabled"):
        for name in ("verifier_enabled", "live_connectors_enabled"):
            if investigation.get(name):
                findings.append(f"investigation.{name}: needs investigation.enabled: true")
    if investigation.get("monthly_budget_usd") is not None or investigation.get("budget_alert_email"):
        if not investigation.get("enabled"):
            findings.append("investigation.monthly_budget_usd and investigation.budget_alert_email: need investigation.enabled: true")
        if (investigation.get("monthly_budget_usd") is None) != (not investigation.get("budget_alert_email")):
            findings.append("investigation.monthly_budget_usd and investigation.budget_alert_email: set both (a limit and who to tell) or neither")
    if investigation.get("bridge_warmup_minutes") is not None and not investigation.get("enabled"):
        findings.append("investigation.bridge_warmup_minutes: needs investigation.enabled: true")
    if investigation.get("reviewer_role_import_id") and not (investigation.get("enabled") and investigation.get("manage_reviewer_role")):
        findings.append("investigation.reviewer_role_import_id: needs investigation.enabled and investigation.manage_reviewer_role: true")
    if investigation.get("enabled") and not capabilities.get("investigation", {}).get("deploy_built"):
        findings.append("investigation.enabled: this version doesn't list the feature's infrastructure as built "
                        "(params/capabilities.yaml investigation.deploy_built). Set it false")
    if investigation.get("live_connectors_enabled") and not capabilities.get("investigation", {}).get("live_connectors_built"):
        findings.append("investigation.live_connectors_enabled: this version doesn't list the AgentCore Gateway documents "
                        "target as built (params/capabilities.yaml investigation.live_connectors_built). Use the built-in local tools: set it false")
    channel = resolved.get("channels", {}).get("reminder")
    reminders = resolved.get("reminders", {})
    if channel == "voice" and not reminders.get("caller_id_number"):
        findings.append("channels.reminder: voice needs reminders.caller_id_number (an org phone number)")
    if channel == "sms" and not reminders.get("sms_from_number"):
        findings.append("channels.reminder: sms needs reminders.sms_from_number (an org SMS number)")

    return findings


# --------------------------------------------------------------------------- tfvars

def scenario_values(manifest: dict, pack_dir: Path) -> dict[str, Any]:
    """Resolve a manifest's scenario_inputs ('file.yaml#dotted.key') from a scenario pack.

    A trailing '?' marks an optional input: when the pack leaves the key out (or a
    value on the path is null) the variable is skipped so its Terraform default applies.
    The file itself must still exist.
    """
    values: dict[str, Any] = {}
    for variable, ref in (manifest.get("scenario_inputs") or {}).items():
        optional = ref.endswith("?")
        file_part, key = ref.rstrip("?").split("#", 1)
        path = (pack_dir / file_part).resolve()
        if pack_dir.resolve() not in path.parents:
            raise KeyError(f"scenario input '{variable}' points outside the scenario pack")
        if not path.exists():
            raise KeyError(f"scenario input '{variable}': {file_part} not found in pack '{pack_dir.name}'")
        found, value = get_path(load_yaml(path) or {}, key)
        if optional and (not found or value is None):
            continue
        if not found:
            raise KeyError(f"scenario input '{variable}': key '{key}' not found in {file_part}")
        values[variable] = value
    return values


def to_tfvars(params: dict, module_dir: Path, schema: dict | None = None, journey_dir: Path | None = None) -> dict[str, Any]:
    """Build the Terraform variables for one module from its manifest's parameters and scenario inputs."""
    schema = schema if schema is not None else load_json(SCHEMA_PATH)
    journey_dir = journey_dir if journey_dir is not None else REPO_ROOT / "journey"
    manifest_path = module_dir / "connector.yaml" if (module_dir / "connector.yaml").exists() else module_dir / "module.yaml"
    if not manifest_path.exists():
        raise FileNotFoundError(f"{manifest_path} not found")
    manifest = load_yaml(manifest_path) or {}
    wanted = manifest.get("parameters", [])

    resolved = apply_defaults(schema, params)
    tfvars: dict[str, Any] = {}
    for dotted in wanted:
        found, value = get_path(resolved, dotted)
        if not found:
            raise KeyError(f"{manifest_path.name} asks for '{dotted}', which isn't in the parameters file or schema defaults")
        for name, leaf in flatten(value, dotted.replace(".", "_")).items():
            if leaf is not None:
                tfvars[name] = leaf

    if manifest.get("scenario_inputs"):
        pack_dir = journey_dir / resolved["scenario"]["pack"]
        if not pack_dir.is_dir():
            raise KeyError(f"scenario pack '{resolved['scenario']['pack']}' not found under journey/")
        tfvars.update(scenario_values(manifest, pack_dir))
    return tfvars


# --------------------------------------------------------------------------- CLI

def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_validate = sub.add_parser("validate", help="validate a parameters file")
    p_validate.add_argument("file", type=Path)
    p_tf = sub.add_parser("to-tfvars", help="write Terraform variables for one module")
    p_tf.add_argument("file", type=Path)
    p_tf.add_argument("--module", required=True,
                      help="module folder name (08-ehr-data), or connectors/<name> for a connector with code")
    p_tf.add_argument("--modules-dir", type=Path, default=MODULES_DIR, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if not args.file.exists():
        return fail_usage(f"{args.file} not found")
    try:
        params = load_yaml(args.file)
    except Exception as exc:  # noqa: BLE001 - report YAML errors without their content
        return fail_usage(f"{args.file} is not valid YAML ({type(exc).__name__})")

    findings = validate(params)
    if findings:
        return report(findings, f"{args.file}: invalid parameters")

    if args.command == "validate":
        print(f"{args.file}: valid")
        return EXIT_OK

    module_dir = (REPO_ROOT / args.module) if args.module.startswith("connectors/") else args.modules_dir / args.module
    try:
        tfvars = to_tfvars(params, module_dir)
    except (FileNotFoundError, KeyError) as exc:
        return fail_usage(str(exc))
    out = module_dir / "infra" / TFVARS_NAME
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(tfvars, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out} ({len(tfvars)} variables)")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
