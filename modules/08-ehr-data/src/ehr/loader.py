"""Load synthetic FHIR bundles into the EHR backend.

Usage (from the module folder, or a copy of it):
    PYTHONPATH=src:lib python -m ehr.loader --bundles <folder of FHIR bundles>
    PYTHONPATH=src:lib python -m ehr.loader --delete-external      # external FHIR cleanup

The backend (dynamodb, healthlake or external_fhir) comes from the module's
Terraform outputs, like the table name. Records go to the backend's record
store; verification lookups always go to DynamoDB. On a shared external
server, IDs get the deployment's prefix (cc-<deployment>-) and every resource
gets a deployment tag, so --delete-external can find and remove them.

By default the table name and EHR configuration come from this module's
Terraform outputs (`terraform -chdir=infra output -json`). Override with
--table and --config-file.

Safety:
- Refuses any bundle that contains a resource without the HTEST
  ("test health data") tag. CareConnect is a demo; this is a guard against
  loading real patient data by mistake.
- Prints counts only, never patient data.
- Idempotent: loading the same bundles again leaves the same state. Each
  patient's verification lookup is rebuilt, so changing the configured
  verification factors only needs a reload.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from . import fhir, matching
from .backends.dynamodb import DynamoDbBackend, resource_item
from .backends.factory import make_backend
from .backends.fhir import WRITE_ORDER, deployment_tag
from .operations import Settings

MODULE_DIR = Path(__file__).resolve().parents[2]


class UntaggedData(ValueError):
    pass


def resources(bundle: dict) -> list[dict]:
    return [entry["resource"] for entry in bundle.get("entry", [])]


def check_tagged(bundle: dict) -> bool:
    return bool(bundle.get("entry")) and all(fhir.is_tagged(r) for r in resources(bundle))


REFERENCE = re.compile(r"^([A-Z][A-Za-z]+)/([A-Za-z0-9.-]{1,64})$")


def namespace(found: list[dict], prefix: str) -> list[dict]:
    """For a shared server: prefix every ID and relative reference, and tag each resource with the deployment."""
    if not prefix:
        return found
    tag = deployment_tag(prefix)

    def rewrite(node):
        if isinstance(node, dict):
            out = {}
            for key, value in node.items():
                if key == "reference" and isinstance(value, str) and REFERENCE.match(value):
                    rtype, rid = REFERENCE.match(value).groups()
                    value = f"{rtype}/{rid if rid.startswith(prefix) else prefix + rid}"
                out[key] = rewrite(value)
            return out
        if isinstance(node, list):
            return [rewrite(v) for v in node]
        return node

    result = []
    for resource in found:
        r = rewrite(resource)
        if not r["id"].startswith(prefix):
            r["id"] = prefix + r["id"]
        tags = r.setdefault("meta", {}).setdefault("tag", [])
        if tag not in tags:
            tags.append(tag)
        result.append(r)
    return result


def lookup_ref_sk(profile: str) -> str:
    """The patient's reference to its lookup for a profile ('' is the default verification)."""
    return f"LOOKUPREF#{profile}" if profile else "LOOKUPREF"


def profile_lookup_items(patient: dict, settings: Settings) -> dict[str, tuple[list[dict], Optional[str]]]:
    """For each verification profile: the lookup items for a patient (hashed factors) and the lookup key."""
    patient_id = patient["id"]
    out: dict[str, tuple[list[dict], Optional[str]]] = {}
    for profile in settings.profile_names():
        primary_factors, disambiguation_factors = settings.factors(profile)
        primary = {f: matching.from_patient(f, patient) for f in primary_factors}
        key = matching.lookup_key(primary_factors, primary)
        items: list[dict] = []
        if key:
            disambiguation = {}
            for factor in disambiguation_factors:
                value = matching.from_patient(factor, patient)
                if value:
                    disambiguation[factor] = matching.factor_hash(factor, value)
            items.append({"pk": key, "sk": f"PATIENT#{patient_id}", "disambiguation": disambiguation})
            items.append({"pk": f"PATIENT#{patient_id}", "sk": lookup_ref_sk(profile), "lookup_key": key})
        out[profile] = (items, key)
    return out


def lookup_items(patient: dict, settings: Settings) -> tuple[list[dict], Optional[str]]:
    """Verification lookup items for a patient across every profile, and the default lookup key."""
    per_profile = profile_lookup_items(patient, settings)
    return [i for items, _ in per_profile.values() for i in items], per_profile[""][1]


def patient_items(bundle: dict, settings: Settings) -> tuple[str, list[dict], Optional[str]]:
    """Return (patient_id, items to write, lookup key or None)."""
    found = resources(bundle)
    patient = next((r for r in found if r["resourceType"] == "Patient"), None)
    if patient is None:
        raise ValueError("bundle has no Patient resource")
    patient_id = patient["id"]
    items = [resource_item(patient_id, r) for r in found]
    lookups, key = lookup_items(patient, settings)
    return patient_id, items + lookups, key


def load(backend: Any, bundle_paths: list[Path], settings: Settings, prefix: str = "") -> dict:
    """Load bundles into any backend. Raises UntaggedData (naming the file) before writing anything if any bundle is untagged.

    Records go to the backend's record store (the DynamoDB table, or the FHIR
    store for the HealthLake and external backends). Verification lookups
    always go to DynamoDB, so verification answers never reach a FHIR store.
    """
    bundles = []
    for path in bundle_paths:
        bundle = json.loads(path.read_text(encoding="utf-8"))
        if not check_tagged(bundle):
            raise UntaggedData(f"{path.name}: every resource must carry the HTEST tag; refusing to load")
        bundles.append(bundle)

    control: DynamoDbBackend = getattr(backend, "control", backend)
    counts = {"patients": 0, "resources": 0, "lookups": 0, "stale_lookups_removed": 0}
    target = f"{type(backend).__name__}|{getattr(getattr(backend, 'fhir', None), 'base_url', '')}|{prefix}"
    state = control._get("LOADER#STATE", "STATE")  # noqa: SLF001 - same package
    loaded_ids: set[str] = set()
    for bundle in bundles:
        found = namespace(resources(bundle), prefix)
        patient = next((r for r in found if r["resourceType"] == "Patient"), None)
        if patient is None:
            raise ValueError("bundle has no Patient resource")
        patient_id = patient["id"]
        per_profile = profile_lookup_items(patient, settings)
        lookups = [i for items, _ in per_profile.values() for i in items]
        key = per_profile[""][1]
        for profile, (_, profile_key) in per_profile.items():
            previous = control._get(f"PATIENT#{patient_id}", lookup_ref_sk(profile))  # noqa: SLF001 - same package
            if previous and previous.get("lookup_key") != profile_key:
                control.delete(previous["lookup_key"], f"PATIENT#{patient_id}")
        backend.write_records(patient_id, found)
        control.batch_put(lookups)
        loaded_ids.add(patient_id)
        counts["patients"] += 1
        counts["resources"] += len(found)
        counts["lookups"] += 1 if key else 0

    # Switched backend or ID prefix since the last load? Lookups left from the
    # previous record store point at patient IDs that no longer exist here, and
    # would make verification return multiple matches. Remove them.
    if state is None or state.get("target") != target:
        for ref in control.lookup_refs():
            patient_key = ref["pk"]
            if patient_key.removeprefix("PATIENT#") not in loaded_ids:
                control.delete(ref["lookup_key"], patient_key)
                control.delete(patient_key, ref["sk"])
                counts["stale_lookups_removed"] += 1
    control.put({"pk": "LOADER#STATE", "sk": "STATE", "target": target})
    return counts


# Dependents first, Patient last, so strict servers accept each delete.
DELETE_ORDER = list(reversed(WRITE_ORDER))


def delete_external(fhir_client: Any, prefix: str) -> dict[str, int]:
    """Delete every resource tagged with this deployment from a shared FHIR server. Returns counts by type."""
    tag = deployment_tag(prefix)
    counts: dict[str, int] = {}
    for rtype in DELETE_ORDER:
        found = list(fhir_client.search(rtype, {"_tag": f"{tag['system']}|{tag['code']}", "_count": "100"}, max_pages=20))
        for resource in found:
            if resource["id"].startswith(prefix):
                fhir_client.delete(rtype, resource["id"])
                counts[rtype] = counts.get(rtype, 0) + 1
    return counts


def terraform_outputs(infra_dir: Path) -> dict:
    result = subprocess.run(
        ["terraform", f"-chdir={infra_dir}", "output", "-json"], capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("couldn't read Terraform outputs; deploy the module first or pass --table and --config-file")
    return {k: v["value"] for k, v in json.loads(result.stdout).items()}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bundles", type=Path, help="folder of FHIR bundle JSON files (required unless --delete-external)")
    parser.add_argument("--table", help="DynamoDB table name (default: Terraform output table_name)")
    parser.add_argument("--config-file", type=Path, help="EHR configuration JSON (default: Terraform output ehr_config)")
    parser.add_argument("--backend", choices=["dynamodb", "healthlake", "external_fhir"],
                        help="EHR backend (default: Terraform output ehr_backend, else dynamodb)")
    parser.add_argument("--fhir-base-url", help="FHIR base URL (default: Terraform output fhir_base_url)")
    parser.add_argument("--id-prefix", help="ID prefix on shared servers (default: Terraform output fhir_id_prefix)")
    parser.add_argument("--token-secret-arn", help="Secrets Manager ARN of a bearer token for the external server")
    parser.add_argument("--delete-external", action="store_true",
                        help="delete this deployment's resources from the external FHIR server, then exit")
    parser.add_argument("--region", help="AWS Region (default: your AWS configuration)")
    args = parser.parse_args(argv)

    try:
        if args.delete_external:
            needs_outputs = not (args.backend and args.fhir_base_url and args.id_prefix)
        else:
            # With --table and --config-file (a copy of this folder, no Terraform state),
            # the backend is --backend or dynamodb.
            needs_outputs = not (args.table and args.config_file)
        outputs = terraform_outputs(MODULE_DIR / "infra") if needs_outputs else {}
        kind = args.backend or outputs.get("ehr_backend") or "dynamodb"
        base_url = args.fhir_base_url or outputs.get("fhir_base_url")
        prefix = args.id_prefix if args.id_prefix is not None else (outputs.get("fhir_id_prefix") or "")
        import boto3

        if args.delete_external:
            if kind != "external_fhir" or not prefix:
                print("error: --delete-external needs the external_fhir backend and an ID prefix", file=sys.stderr)
                return 1
            backend = make_backend(kind, "unused", base_url=base_url, id_prefix=prefix, token_secret_arn=args.token_secret_arn)
            counts = delete_external(backend.fhir, prefix)
            print(f"deleted {sum(counts.values())} resources tagged for this deployment: "
                  + (", ".join(f"{k} {v}" for k, v in counts.items()) or "none"))
            return 0

        if not args.bundles:
            print("error: --bundles is required", file=sys.stderr)
            return 2
        paths = sorted(args.bundles.glob("*.json"))
        if not paths:
            print(f"error: no .json bundles in {args.bundles}", file=sys.stderr)
            return 2
        table = args.table or outputs["table_name"]
        config = json.loads(args.config_file.read_text()) if args.config_file else json.loads(outputs["ehr_config"])
        settings = Settings.from_config(config)
        client = boto3.client("dynamodb", region_name=args.region) if args.region else boto3.client("dynamodb")
        backend = make_backend(kind, table, client, base_url=base_url, id_prefix=prefix, region=args.region,
                               token_secret_arn=args.token_secret_arn)
        counts = load(backend, paths, settings, prefix=prefix if kind == "external_fhir" else "")
    except (UntaggedData, RuntimeError, ValueError, KeyError) as exc:
        print(f"error: {type(exc).__name__}: {exc}" if not isinstance(exc, KeyError) else f"error: missing setting {exc}",
              file=sys.stderr)
        return 1
    target = table if kind == "dynamodb" else f"{kind} (records) and {table} (verification lookups)"
    print(f"loaded {counts['patients']} patients, {counts['resources']} resources, {counts['lookups']} verification lookups into {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
