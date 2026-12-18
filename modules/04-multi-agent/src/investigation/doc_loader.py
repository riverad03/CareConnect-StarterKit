"""Load synthetic documents into the evidence investigation's document store and passage index.
Usage (from the module folder, or a copy of it), after `terraform apply` with investigation.enabled:
    PYTHONPATH=src:lib python -m investigation.doc_loader --manifest <file.json> [--region <aws-region>]
The manifest is JSON: {"synthetic": true, "documents": [{"subject_key", "doc_id", "version", "source_type", "date",
"references", "path"}]}. subject_key is module 08's opaque key for the patient (the repo's scripts/load_documents.py works it
out from the scenario pack). Each document goes through ingest (canonical text, hash, passage boundaries), then into the
S3 document store and the DynamoDB index. The bucket and table come from this module's Terraform outputs.
Safety:
- Refuses a manifest that doesn't say "synthetic": true. CareConnect is a demo: this guards against loading real records.
- Idempotent: the same version with the same text is skipped; the same version with different text is refused (versions
  are immutable; add a new version instead).
- Prints counts only, never document text.
"""
from __future__ import annotations
import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional
from .documents import DocumentStore, ImmutableVersion
from .index import PassageIndex
from .ingest import IngestError, ingest
MODULE = Path(__file__).resolve().parents[2]
def load(manifest: dict, documents: DocumentStore, index: PassageIndex, base: Path = Path(".")) -> dict:
    """Ingest and store every document. Returns counts. Raises ValueError for a manifest that isn't synthetic or is malformed."""
    if manifest.get("synthetic") is not True:
        raise ValueError('the manifest must say "synthetic": true (synthetic data only)')
    counts = {"stored": 0, "unchanged": 0, "passages": 0, "subjects": 0}
    subjects = set()
    for entry in manifest.get("documents") or []:
        text = (base / entry["path"]).read_text(encoding="utf-8")
        canonical, doc = ingest(entry["doc_id"], int(entry["version"]), entry["subject_key"], entry["source_type"], entry["date"], text,
                                references=tuple(entry.get("references") or ()))
        if documents.put(canonical, doc):
            counts["stored"] += 1
        else:
            counts["unchanged"] += 1
        counts["passages"] += index.add(doc, canonical)          # index writes are keyed, so a repeat overwrites the same items
        subjects.add(entry["subject_key"])
    counts["subjects"] = len(subjects)
    return counts
def terraform_outputs(infra: Path = MODULE / "infra") -> dict:
    raw = subprocess.run(["terraform", f"-chdir={infra}", "output", "-json"], capture_output=True, text=True, check=True).stdout
    return {k: v["value"] for k, v in json.loads(raw).items()}
def main(argv: Optional[list[str]] = None, out: Callable[[str], None] = print, outputs: Callable[[], dict] = terraform_outputs,
         stores: Optional[Callable[[str, str, Optional[str]], tuple[Any, Any]]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--region")
    parser.add_argument("--bucket", help="override the bucket from Terraform outputs")
    parser.add_argument("--table", help="override the table from Terraform outputs")
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        out(f"couldn't read the manifest ({type(exc).__name__})")
        return 1
    bucket, table = args.bucket, args.table
    if not (bucket and table):
        found = outputs()
        bucket, table = bucket or found.get("investigation_bucket", "-"), table or found.get("investigation_table", "-")
    if "-" in (bucket, table):
        out("the evidence investigation isn't deployed (investigation_bucket or investigation_table is -): apply module 04 with investigation.enabled")
        return 2
    if stores is None:
        import boto3
        from .documents import S3DocumentStore
        from .index import DynamoPassageIndex
        session = boto3.session.Session(region_name=args.region)
        documents, index = S3DocumentStore(bucket, session.client("s3")), DynamoPassageIndex(table, session.client("dynamodb"))
    else:
        documents, index = stores(bucket, table, args.region)
    try:
        counts = load(manifest, documents, index, Path(args.manifest).parent)
    except (ValueError, KeyError, IngestError, ImmutableVersion, OSError) as exc:
        out(f"stopped: {type(exc).__name__}: {exc}")          # fixed messages, key names or paths; never document text
        return 1
    out(f"documents: {counts['stored']} stored, {counts['unchanged']} unchanged; passages indexed: {counts['passages']}; patients: {counts['subjects']}")
    return 0
if __name__ == "__main__":
    sys.exit(main())
