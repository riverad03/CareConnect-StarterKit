"""Module 03's AVA types must match module 04's version 2 contracts (a module can't read the other's files, so the repo checks it)."""
import json
import re
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
def test_the_ava_response_type_matches_module_4s_investigation_response():
    ava_tf = (ROOT / "modules/03-agentic-self-service/infra/ava.tf").read_text(encoding="utf-8")
    line = next(l for l in ava_tf.splitlines() if "InvestigationCheckResult = {" in l)
    declared = set(re.findall(r"(\w+) = \"", line.split("{", 1)[1]))
    contract = json.loads((ROOT / "modules/04-multi-agent/schemas/investigation_response.schema.json").read_text(encoding="utf-8"))
    assert declared == set(contract["properties"])
def test_the_result_tool_inputs_are_what_module_4s_result_request_requires():
    ava_tf = (ROOT / "modules/03-agentic-self-service/infra/ava.tf").read_text(encoding="utf-8")
    block = ava_tf.split("investigation_shapes = merge({}, [for _ in local.investigation_on : {", 1)[1].split("}]...)", 1)[0]
    inputs = set(re.findall(r"^\s+(\w+)\s+= \{ type", block, re.M))
    contract = json.loads((ROOT / "modules/04-multi-agent/schemas/investigation_result_request.schema.json").read_text(encoding="utf-8"))
    assert inputs == set(contract["required"])
def test_module_3_reads_the_outputs_module_4_publishes():
    manifest = (ROOT / "modules/04-multi-agent/module.yaml").read_text(encoding="utf-8")
    for name in ("check_v2_action_id", "check_v2_action_name", "result_action_id", "result_action_name"):
        assert name in manifest
        assert name in (ROOT / "modules/03-agentic-self-service/module.yaml").read_text(encoding="utf-8")
def test_module_4s_copy_of_the_facts_reply_agrees_with_module_8s_examples():
    import jsonschema
    mine = json.loads((ROOT / "modules/04-multi-agent/schemas/coverage_facts_reply.schema.json").read_text(encoding="utf-8"))
    theirs = ROOT / "modules/08-ehr-data/schemas/examples"
    ok = json.loads((theirs / "get_coverage_facts_for_subject.output.ok.json").read_text(encoding="utf-8"))
    jsonschema.validate(ok, mine)
    for name in ("raw_patient_id", "status_value"):                       # what module 8 refuses, module 4 refuses
        bad = json.loads((theirs / f"get_coverage_facts_for_subject.output.invalid.{name}.json").read_text(encoding="utf-8"))
        try:
            jsonschema.validate(bad, mine)
        except jsonschema.ValidationError:
            continue
        raise AssertionError(f"module 4 accepts what module 8 refuses: {name}")
    assert json.loads((ROOT / "modules/08-ehr-data/schemas/get_coverage_facts_for_subject.output.schema.json").read_text(encoding="utf-8"))["properties"]["facts"] == mine["properties"]["facts"]
