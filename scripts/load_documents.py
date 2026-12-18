#!/usr/bin/env python3
"""Load the scenario pack's synthetic documents into module 04's evidence investigation, and write driver inputs.
Usage:
    uv run scripts/load_documents.py params/<deployment>.yaml                       # load the documents
    uv run scripts/load_documents.py params/<deployment>.yaml --verify-file p1      # write a verify file for corpus patient p1
Reads scenario.pack from the parameters file and journey/<pack>/data/documents/documents.yaml. Each patient's documents are
filed under module 08's opaque subject_key for that patient (the same one-way hash module 08 returns), worked out here with
module 08's own function so the two can't drift. Then it runs module 04's loader (src/investigation/doc_loader.py), which
ingests and stores them. Prints counts only, never document text.
--verify-file KEY writes module 04's .build/try-verify-<KEY>.json: module 08's verify_patient input for that corpus patient,
read from the pack's synthetic FHIR record, for the evidence investigation driver. Prints the path only.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import REPO_ROOT, load_yaml  # noqa: E402
import params as params_tool  # noqa: E402
M04 = REPO_ROOT / "modules" / "04-multi-agent"
M08 = REPO_ROOT / "modules" / "08-ehr-data"
def module_08_function(module: str, name: str):
    """A function from module 08's own code (ehr.<module>), so the subject key and the factors match what module 08 does."""
    for path in (str(M08 / "src"), str(M08 / "lib")):
        if path not in sys.path:
            sys.path.insert(0, path)
    return getattr(__import__(f"ehr.{module}", fromlist=[name]), name)
def manifest(pack_dir: Path) -> dict:
    corpus = load_yaml(pack_dir / "data" / "documents" / "documents.yaml") or {}
    subject_key = module_08_function("operations", "subject_key")
    patients = corpus.get("patients") or {}
    folder = pack_dir / "data" / "documents"
    return {"synthetic": True, "documents": [
        {"subject_key": subject_key(patients[d["patient"]]), "doc_id": d["doc_id"], "version": d["version"], "source_type": d["source_type"],
         "date": str(d["date"]), "references": d.get("references") or [], "path": str(folder / d["file"])}
        for d in corpus.get("documents") or []]}
def verify_input(pack_dir: Path, key: str) -> dict:
    """module 08 verify_patient input for one corpus patient: the pack's primary and disambiguation factors, from their FHIR Patient."""
    corpus = load_yaml(pack_dir / "data" / "documents" / "documents.yaml") or {}
    patient_id = (corpus.get("patients") or {}).get(key)
    if not patient_id:
        raise KeyError(f"no corpus patient {key!r} in documents.yaml")
    verification = (load_yaml(pack_dir / "steps" / "1-front-door.yaml") or {}).get("verification") or {}
    # The disambiguation factors too: the front door asks for them when two records share the primary factors (as one corpus
    # patient does), and module 08 accepts them alongside the primary ones.
    factors = list(verification.get("primary_factors") or []) + list(verification.get("disambiguation_factors") or [])
    raw = module_08_function("matching", "FACTORS")
    for bundle in sorted((pack_dir / "data" / "fhir").glob("*.json")):
        for e in json.loads(bundle.read_text(encoding="utf-8")).get("entry") or []:
            r = e.get("resource") or {}
            if r.get("resourceType") == "Patient" and r.get("id") == patient_id:
                return {f: raw[f][1](r) for f in factors}
    raise KeyError(f"corpus patient {key!r} has no Patient record in data/fhir")
def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("params")
    parser.add_argument("--verify-file", metavar="KEY", help="write the verify file for a corpus patient (p1 ... p5) instead of loading")
    args = parser.parse_args(argv)
    data = load_yaml(Path(args.params))
    findings = params_tool.validate(data)
    if findings:
        return params_tool.report(findings, f"{args.params}: invalid parameters")
    resolved = params_tool.apply_defaults(params_tool.load_json(params_tool.SCHEMA_PATH), data)
    pack_dir = REPO_ROOT / "journey" / resolved["scenario"]["pack"]
    if args.verify_file:
        path = M04 / ".build" / f"try-verify-{args.verify_file}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(verify_input(pack_dir, args.verify_file)) + "\n", encoding="utf-8")
        path.chmod(0o600)
        print(f"wrote {path.relative_to(REPO_ROOT)}")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "manifest.json"
        file.write_text(json.dumps(manifest(pack_dir)), encoding="utf-8")
        env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(M04 / "src"), str(M04 / "lib")])}
        return subprocess.run([sys.executable, "-m", "investigation.doc_loader", "--manifest", str(file), "--region", resolved["aws"]["region"]],
                              cwd=M04, env=env, check=False).returncode
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
