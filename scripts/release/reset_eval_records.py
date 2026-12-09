#!/usr/bin/env python3
"""Remove the records the evals created in module 08's table, so the evals have test data again.

Removes, under the scenario pack's synthetic patients only:
    RES#MedicationRequest#<id>    status draft, ID not in the pack's bundles (renewals the evals confirmed)
    RES#Task#<id>                 ID not in the pack's bundles (benefits cases)
    RES#CommunicationRequest#<id> ID not in the pack's bundles (requests for a call)
    GUARD#MedicationRequest#*, GUARD#Task#*, GUARD#CommunicationRequest#*   (duplicate-change guards)

Never removes a loaded synthetic record (any ID in journey/<pack>/data/fhir), an active
MedicationRequest, an Appointment, a Patient, or LOOKUP, LOOKUPREF and SESSION items.
Works for every pack (--pack careconnect-health, --pack careconnect-labs, ...).

Covers module 08's dynamodb backend only. On healthlake or external_fhir the records are on
the FHIR server, so it refuses (exit 1, nothing deleted), even on a dry run.

Dry run by default: lists what it would remove and the counts. --apply deletes, and only
when exactly --expect N items are selected (run the dry run first and pass its count).
Prints patients by their position in the pack (patient[<index>]) and sort keys only, never
patient data. In a shared sandbox, ask whoever owns it before deleting.

Usage:
    uv run scripts/release/reset_eval_records.py --deployment <d> --region <aws-region> [--pack <pack>]
    uv run scripts/release/reset_eval_records.py --deployment <d> --region <aws-region> [--pack <pack>] --apply --expect N

Needs dynamodb:Query and dynamodb:DeleteItem on module 08's table, lambda:GetFunctionConfiguration
on module 08's read function and ssm:GetParametersByPath on /careconnect/<d>/08-ehr-data.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import EXIT_FINDINGS, EXIT_OK, fail_usage  # noqa: E402
import _records  # noqa: E402


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--region", required=True, help="AWS Region")
    parser.add_argument("--pack", default="careconnect-health", help="scenario pack folder under journey/")
    parser.add_argument("--apply", action="store_true", help="delete the selected items (default: dry run, list only)")
    parser.add_argument("--expect", type=int, help="with --apply: the number of items the dry run selected; refuses on any other count")
    args = parser.parse_args(argv)
    if args.apply and args.expect is None:
        return fail_usage("--apply needs --expect N (the count from the dry run)")
    pack = REPO / "journey" / args.pack
    patients = _records.pack_patient_ids(pack)
    if not patients:
        return fail_usage(f"no synthetic patients found for pack '{args.pack}'")

    import boto3

    session = boto3.session.Session(region_name=args.region)
    # On healthlake or external_fhir, the eval records live on the FHIR server, not in the table.
    backend = _records.ehr_backend(session, args.deployment)
    if backend != "dynamodb":
        print(_records.refusal(backend))
        return EXIT_FINDINGS
    table = _records.ehr_table(session, args.deployment)
    ddb = session.client("dynamodb")
    loaded = _records.bundle_ids(pack)

    selected: list[tuple[str, str]] = []
    for i, pid in enumerate(patients):
        for key in sorted(_records.eval_keys(ddb, table, pid, loaded)):
            print(f"patient[{i}] {key[1]}")
            selected.append(key)
    kinds = dict(sorted(Counter(_records.kind_of(sk) for _, sk in selected).items()))
    print(f"selected {len(selected)} items under {len({pk for pk, _ in selected})} patients: {kinds}; "
          f"bundle records kept: {len(loaded)}")
    if not args.apply:
        print("dry run: nothing deleted" + (f"; to delete: --apply --expect {len(selected)}" if selected else ""))
        return EXIT_OK
    if len(selected) != args.expect:
        print(f"refusing: selected {len(selected)}, expected {args.expect}; nothing deleted")
        return EXIT_FINDINGS
    print(f"deleted {_records.delete(ddb, table, selected)} items")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
