"""Tests for scripts/check_manifests.py and scripts/check_readmes.py (Requirements 2 and 3)."""

from __future__ import annotations

import check_manifests
import check_readmes
from _common import REPO_ROOT
from conftest import valid_manifest

TEMPLATE = (REPO_ROOT / "scripts" / "templates" / "module-README.md").read_text(encoding="utf-8")


def shared_dir(tmp_path, helpers=("logs",)):
    d = tmp_path / "shared" / "python" / "careconnect_lib"
    d.mkdir(parents=True, exist_ok=True)
    for h in helpers:
        (d / f"{h}.py").write_text("", encoding="utf-8")
    return d


# ------------------------------------------------------------------ manifests (Requirement 2)

def test_valid_manifest_passes(tmp_path, make_module):  # 2.1, 2.2
    make_module(manifest=valid_manifest(helpers=["logs"]))
    assert check_manifests.check(tmp_path / "modules", shared_dir(tmp_path)) == []


def test_missing_manifest(tmp_path, make_module):  # 2.2
    make_module()
    findings = check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))
    assert any("module.yaml: missing" in f for f in findings)


def test_schema_violation(tmp_path, make_module):  # 2.2
    make_module(manifest=valid_manifest(steps=[9]))
    findings = check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))
    assert any("steps.0" in f for f in findings), findings


def test_unknown_field_rejected(tmp_path, make_module):  # 2.2
    make_module(manifest=valid_manifest(extra="x"))
    assert check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))


def test_folder_name_must_match(tmp_path, make_module):  # 2.2
    make_module(name="08-wrong", manifest=valid_manifest())
    findings = check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))
    assert any("id and name give '08-ehr-data'" in f for f in findings)


def test_missing_dependency(tmp_path, make_module):  # 2.3
    make_module(manifest=valid_manifest(depends_on=[{"module": "99-nope", "outputs": ["x"]}]))
    findings = check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))
    assert any("'99-nope' does not exist" in f for f in findings)


def test_existing_dependency_passes(tmp_path, make_module):  # 2.3
    make_module(manifest=valid_manifest())
    make_module(
        name="01-front-door",
        manifest=valid_manifest(id="01", name="front-door", depends_on=[{"module": "08-ehr-data", "outputs": ["ehr_function_name"]}]),
    )
    assert check_manifests.check(tmp_path / "modules", shared_dir(tmp_path)) == []


def test_unknown_helper(tmp_path, make_module):
    make_module(manifest=valid_manifest(helpers=["nope"]))
    findings = check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))
    assert any("helper 'nope' not found" in f for f in findings)


# ------------------------------------------------------------------ READMEs (Requirement 3)

def test_template_has_every_section_in_order():  # 3.1
    assert check_readmes.check_text(TEMPLATE) == []


def test_missing_section_reported():  # 3.2
    text = TEMPLATE.replace("## Cost\n", "")
    assert "missing section 'Cost'" in check_readmes.check_text(text)


def test_out_of_order_reported():  # 3.2
    text = TEMPLATE.replace("## Deploy\n", "## TEMP\n").replace("## Teardown\n", "## Deploy\n").replace("## TEMP\n", "## Teardown\n")
    assert any("out of order" in p for p in check_readmes.check_text(text))


def test_headings_inside_code_fences_ignored():
    text = "```\n## Cost\n```\n"
    assert "missing section 'Cost'" in check_readmes.check_text(text)


def test_module_without_readme(tmp_path, make_module):
    make_module(manifest=valid_manifest())
    findings = check_readmes.check(tmp_path / "modules")
    assert any("README.md: missing" in f for f in findings)


MEETING_TF = "# This is where Genesys Cloud and AWS meet:\n# the data action calls the function.\nresource \"x\" \"y\" {}\n"


def test_module_with_template_readme_passes(tmp_path, make_module):
    diagram = check_readmes.MERMAID.findall(TEMPLATE)[0]
    make_module(manifest=valid_manifest(),
                files={"README.md": TEMPLATE, "architecture.mmd": diagram, "infra/main.tf": MEETING_TF})
    assert check_readmes.check(tmp_path / "modules") == []


# ------------------------------------------------------------------ manifest vs Terraform (00-module-contract Requirement 3)

SSM_TF = """locals {
  published = {
    table_name = aws_dynamodb_table.t.name
    # a comment
    api_url    = aws_apigatewayv2_api.a.api_endpoint
  }
}
"""

READS_TF = """locals {
  ehr_path = "/careconnect/${var.deployment_name}/08-ehr-data"
  table    = lookup(local.p, "${local.ehr_path}/table_name", "")
  policy   = lookup(local.g, "/careconnect/${var.deployment_name}/12-governance/data_protection_policy", "x")
}
"""


def test_published_keys_parse_the_published_map():
    assert check_manifests.published_keys(SSM_TF) == {"table_name", "api_url"}


def test_terraform_reads_follow_path_locals_and_literals(tmp_path):
    infra = tmp_path / "infra"
    infra.mkdir()
    (infra / "main.tf").write_text(READS_TF)
    reads = check_manifests.terraform_reads(infra)
    assert {(r.module, r.key) for r in reads} == {("08-ehr-data", "table_name"), ("12-governance", "data_protection_policy")}
    assert all(r.fallback for r in reads)


def reads_of(tmp_path, tf: str) -> set[tuple[str, str, bool]]:
    infra = tmp_path / "infra"
    infra.mkdir(exist_ok=True)
    (infra / "main.tf").write_text(tf)
    return {(r.module, r.key, r.fallback) for r in check_manifests.terraform_reads(infra)}


def test_outputs_of_lookup_and_index_reads_detected(tmp_path):
    tf = """locals {
  a = lookup(local.outputs_of["08-ehr-data"], "table_name", "")
  b = jsondecode(local.outputs_of["01-front-door"]["queue_ids"])
}
"""
    assert reads_of(tmp_path, tf) == {("08-ehr-data", "table_name", True), ("01-front-door", "queue_ids", False)}


def test_alias_reads_detected(tmp_path):
    tf = """locals {
  gov      = local.outputs_of["12-governance"]
  arn      = lookup(local.gov, "genesys_secret_arn", "")
  delegate = lookup(local.outputs_of, "04-multi-agent", {})
  id       = lookup(local.delegate, "check_action_id")
  policy   = lookup(
    local.gov, "data_protection_policy",
    templatefile("${path.module}/p.json.tftpl", { name = "x" }),
  )
}
"""
    assert reads_of(tmp_path, tf) == {
        ("12-governance", "genesys_secret_arn", True),
        ("12-governance", "data_protection_policy", True),
        ("04-multi-agent", "check_action_id", False),
    }


def test_data_source_path_read_detected(tmp_path):
    tf = """locals {
  gov = zipmap(
    [for n in data.aws_ssm_parameters_by_path.governance.names : reverse(split("/", n))[0]],
    nonsensitive(data.aws_ssm_parameters_by_path.governance.values),
  )
  arn = lookup(local.gov, "genesys_secret_arn", "")
}
data "aws_ssm_parameters_by_path" "governance" {
  path = "/careconnect/${var.deployment_name}/12-governance"
}
"""
    assert reads_of(tmp_path, tf) == {("12-governance", "genesys_secret_arn", True)}


def test_var_override_counts_as_fallback(tmp_path):
    tf = """locals {
  ids = var.ids != null ? var.ids : jsondecode(local.outputs_of["01-front-door"]["queue_ids"])
}
"""
    assert reads_of(tmp_path, tf) == {("01-front-door", "queue_ids", True)}


SSM_ONE = "locals {\n  published = {\n    table_name = aws_dynamodb_table.t.name\n  }\n}\n"

OPTIONAL_READER = {"depends_on": [{"module": "08-ehr-data", "outputs": ["table_name"], "optional": True}]}


def _optional_findings(tmp_path, make_module, tf: str) -> list[str]:
    make_module(manifest=valid_manifest(outputs=["table_name"]), files={"infra/ssm.tf": SSM_ONE})
    reader = valid_manifest(id="01", name="front-door", outputs=[], **OPTIONAL_READER)
    make_module(name="01-front-door", manifest=reader, files={"infra/main.tf": tf})
    return [f for f in check_manifests.check(tmp_path / "modules", shared_dir(tmp_path)) if "01-front-door" in f]


def test_optional_read_without_fallback_flagged(tmp_path, make_module):
    findings = _optional_findings(tmp_path, make_module, 'locals {\n  t = local.outputs_of["08-ehr-data"]["table_name"]\n}\n')
    assert any("08-ehr-data/table_name comes from an optional dependency but has no fallback" in f for f in findings), findings


def test_optional_read_with_lookup_default_passes(tmp_path, make_module):
    findings = _optional_findings(tmp_path, make_module, 'locals {\n  t = lookup(local.outputs_of["08-ehr-data"], "table_name", "")\n}\n')
    assert findings == []


def test_optional_read_with_var_override_passes(tmp_path, make_module):
    tf = 'locals {\n  t = var.table_name != null ? var.table_name : local.outputs_of["08-ehr-data"]["table_name"]\n}\n'
    assert _optional_findings(tmp_path, make_module, tf) == []


def test_required_dependency_without_naming_precondition_flagged(tmp_path, make_module):
    make_module(manifest=valid_manifest(outputs=["table_name"]), files={"infra/ssm.tf": SSM_ONE})
    reader = valid_manifest(id="01", name="front-door", outputs=[], depends_on=[{"module": "08-ehr-data", "outputs": ["table_name"]}])
    tf = 'locals {\n  t = lookup(local.outputs_of["08-ehr-data"], "table_name", "")\n}\n'
    make_module(name="01-front-door", manifest=reader, files={"infra/main.tf": tf})
    findings = check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))
    assert any("08-ehr-data is required but no precondition names it" in f for f in findings), findings

    named = tf + 'resource "terraform_data" "checks" {\n  lifecycle {\n    precondition {\n      condition     = local.t != ""\n      error_message = "Deploy 08-ehr-data first, with the same deployment name."\n    }\n  }\n}\n'
    (tmp_path / "modules" / "01-front-door" / "infra" / "main.tf").write_text(named)
    assert check_manifests.check(tmp_path / "modules", shared_dir(tmp_path)) == []


def test_outputs_must_match_ssm(tmp_path, make_module):
    make_module(manifest=valid_manifest(outputs=["table_name"]), files={"infra/ssm.tf": SSM_TF})
    findings = check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))
    assert any("publishes 'api_url'" in f for f in findings), findings


def test_undeclared_read_is_reported(tmp_path, make_module):
    make_module(manifest=valid_manifest(outputs=["table_name", "api_url"]), files={"infra/ssm.tf": SSM_TF})
    reader = valid_manifest(id="01", name="front-door", outputs=[])
    make_module(name="01-front-door", manifest=reader, files={"infra/main.tf": READS_TF})
    findings = check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))
    assert any("reads 08-ehr-data/table_name but depends_on doesn't declare it" in f for f in findings), findings


def test_declared_read_of_unpublished_key_is_reported(tmp_path, make_module):
    make_module(manifest=valid_manifest(outputs=["api_url"]), files={"infra/ssm.tf": SSM_TF.replace("table_name", "other")})
    reader = valid_manifest(id="01", name="front-door", outputs=[],
                            depends_on=[{"module": "08-ehr-data", "outputs": ["table_name"]}])
    make_module(name="01-front-door", manifest=reader, files={"infra/main.tf": READS_TF.replace(
        'policy   = lookup(local.g, "/careconnect/${var.deployment_name}/12-governance/data_protection_policy", "x")', "")})
    findings = check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))
    assert any("which 08-ehr-data doesn't publish" in f for f in findings), findings


def test_optional_dependency_is_accepted(tmp_path, make_module):
    make_module(manifest=valid_manifest(depends_on=[{"module": "01-front-door", "outputs": ["x"], "optional": True}]))
    make_module(name="01-front-door", manifest=valid_manifest(id="01", name="front-door"))
    assert check_manifests.check(tmp_path / "modules", shared_dir(tmp_path)) == []


# ------------------------------------------------------------------ banner and diagram (00-module-contract 4.3, 7.2)

MMD = "%% comment\nflowchart LR\n  A --> B\n"


def readme_with(diagram: str, banner: bool = True) -> str:
    text = TEMPLATE if banner else TEMPLATE.replace("Demo only", "Demo")
    return check_readmes.MERMAID.sub(lambda _: f"```mermaid\n{diagram}\n```", text, count=1)


def test_template_passes_banner_and_has_one_diagram():
    assert check_readmes.check_banner(TEMPLATE) == []
    assert len(check_readmes.MERMAID.findall(TEMPLATE)) == 1


def test_diagram_must_match_mmd_ignoring_comments():
    assert check_readmes.check_diagram(readme_with("flowchart LR\n  A --> B"), MMD) == []
    assert check_readmes.check_diagram(readme_with("flowchart LR\n  A --> C"), MMD)
    assert check_readmes.check_diagram(TEMPLATE.replace("```mermaid", "```text"), MMD)
    assert check_readmes.check_diagram(readme_with("flowchart LR\n  A --> B"), None) == ["architecture.mmd is missing"]


def test_missing_banner_reported():
    assert check_readmes.check_banner(readme_with("x", banner=False))


def test_extra_sections_after_required_ones_are_allowed():
    assert check_readmes.check_text(TEMPLATE + "\n## Rotating the API key\n\ntext\n") == []


# ------------------------------------------------------------------ participant data (00-standalone-modules Requirement 3)

PD_WRITER = valid_manifest(id="01", name="front-door", participant_data={"writes": ["careconnect.intent"]})
WRITER_FLOW = {"flows/inbound.yaml.tftpl": "- set: careconnect.intent\n"}


def _pd_findings(tmp_path, make_module, manifest: dict, files: dict[str, str]) -> list[str]:
    make_module(name="01-front-door", manifest=PD_WRITER, files=WRITER_FLOW)
    make_module(manifest=manifest, files=files)
    return check_manifests.check(tmp_path / "modules", shared_dir(tmp_path))


def test_declared_participant_data_passes(tmp_path, make_module):
    manifest = valid_manifest(participant_data={"reads": ["careconnect.intent"]})
    files = {"src/ehr/handler.py": 'INTENT = "careconnect.intent"\n', "infra/main.tf": "# careconnect.triage_* keys\n"}
    assert _pd_findings(tmp_path, make_module, manifest, files) == []


def test_undeclared_key_in_code_flagged(tmp_path, make_module):
    findings = _pd_findings(tmp_path, make_module, valid_manifest(),
                            {"src/ehr/handler.py": 'x = attrs.get("careconnect.intent")\n'})
    assert any("08-ehr-data/module.yaml: the module's code uses participant-data key 'careconnect.intent'" in f
               for f in findings), findings


def test_keys_in_lib_and_tests_are_ignored(tmp_path, make_module):
    files = {"lib/careconnect_lib/x.py": '"careconnect.intent"\n', "tests/test_x.py": '"careconnect.intent"\n'}
    assert _pd_findings(tmp_path, make_module, valid_manifest(helpers=[]), files) == []


def test_unknown_key_in_manifest_flagged(tmp_path, make_module):
    findings = _pd_findings(tmp_path, make_module, valid_manifest(participant_data={"writes": ["careconnect.nope"]}), {})
    assert any("names 'careconnect.nope', which scripts/schemas/participant_data.schema.json doesn't declare" in f
               for f in findings), findings


def test_read_with_no_writer_flagged(tmp_path, make_module):
    manifest = valid_manifest(participant_data={"reads": ["careconnect.patient_ref"]})
    findings = _pd_findings(tmp_path, make_module, manifest, {})
    assert any("reads 'careconnect.patient_ref', but no module writes it" in f for f in findings), findings


def test_event_source_is_not_participant_data(tmp_path, make_module):
    files = {"src/ehr/handler.py": 'SOURCE = "careconnect.transcripts"\n',
             "infra/eventbridge.tf": 'source = ["careconnect.followup", "careconnect.assist"]\n'}
    assert _pd_findings(tmp_path, make_module, valid_manifest(), files) == []


def test_every_event_source_in_the_modules_is_known():
    """EVENT_SOURCES lists every careconnect.* value on a source line in module code and Terraform."""
    found = set()
    for module in (REPO_ROOT / "modules").iterdir():
        if module.is_dir() and (module / "module.yaml").exists():
            for path in check_manifests.module_code_files(module):
                for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if "source" in line.lower():
                        found.update(check_manifests.PARTICIPANT_KEY.findall(line))
    assert found, "no event sources found; the scan is broken"
    assert found <= check_manifests.EVENT_SOURCES, found - check_manifests.EVENT_SOURCES


def test_schema_declares_every_key_in_section_13():
    import re
    section = (REPO_ROOT / "modules" / "README.md").read_text(encoding="utf-8").split("## 13. Participant data")[1]
    documented = set(re.findall(r"^\| `(careconnect\.[a-z_]+)`", section, re.M))
    schema = set(check_manifests.load_json(check_manifests.PARTICIPANT_SCHEMA_PATH)["properties"])
    assert documented and documented == schema


# ------------------------------------------------------------------ try block (00-standalone-modules Requirement 6)

def _try_findings(tmp_path, make_module, block: dict, files: dict[str, str] | None = None, require: bool = False) -> list[str]:
    modules = tmp_path / "modules"
    make_module(name="12-governance", manifest=valid_manifest(id="12", name="governance"))
    make_module(name="06-transcription-sentiment", manifest=valid_manifest(
        id="06", name="transcription-sentiment", parameters=["deployment.name", "transcription.genesys_events"],
        outputs=["analyzer_function_name"], depends_on=[{"module": "12-governance", "outputs": ["x"]}]))
    make_module(manifest=valid_manifest() | {"try": block,
                "depends_on": [{"module": "06-transcription-sentiment", "outputs": ["x"]}]}, files=files)
    manifests = {m.name: check_manifests.load_yaml(m / "module.yaml") for m in modules.iterdir()}
    return check_manifests.try_findings(manifests, modules, require=require)


def test_try_block_with_existing_driver_passes(tmp_path, make_module):
    block = {"driver": "ehr.try_it", "dependency_params": {"06-transcription-sentiment": {"transcription.genesys_events": False}}}
    assert _try_findings(tmp_path, make_module, block, {"src/ehr/try_it.py": ""}) == []


def test_try_missing_driver_file_flagged(tmp_path, make_module):
    findings = _try_findings(tmp_path, make_module, {"driver": "ehr.try_it"})
    assert any("try.driver 'ehr.try_it' needs modules/08-ehr-data/src/ehr/try_it.py" in f for f in findings), findings


def test_try_journey_only_with_driver_flagged(tmp_path, make_module):
    findings = _try_findings(tmp_path, make_module, {"journey_only": True, "driver": "ehr.try_it"}, {"src/ehr/try_it.py": ""})
    assert any("journey_only but names a driver" in f for f in findings), findings


def test_try_unknown_also_deploy_flagged(tmp_path, make_module):
    findings = _try_findings(tmp_path, make_module, {"journey_only": True, "also_deploy": ["99-nope"]})
    assert any("also_deploy module '99-nope' does not exist" in f for f in findings), findings


def test_try_dependency_params_outside_try_set_or_unknown_key_flagged(tmp_path, make_module):
    block = {"journey_only": True, "dependency_params": {"01-front-door": {"x": 1},
                                                          "06-transcription-sentiment": {"nope.key": 1}}}
    findings = _try_findings(tmp_path, make_module, block)
    assert any("names '01-front-door', which isn't in the try set" in f for f in findings), findings
    assert any("sets 'nope.key', which 06-transcription-sentiment doesn't list in parameters" in f for f in findings), findings


def test_try_dependency_outputs_pass_when_published_and_paired_with_params(tmp_path, make_module):
    block = {"journey_only": True,
             "dependency_params": {"06-transcription-sentiment": {"transcription.genesys_events": False}},
             "dependency_outputs": {"06-transcription-sentiment": {"analyzer_function_name": "x"}}}
    assert _try_findings(tmp_path, make_module, block) == []


def test_try_dependency_outputs_problems_flagged(tmp_path, make_module):
    block = {"journey_only": True, "dependency_outputs": {"01-front-door": {"x": "1"},
                                                           "06-transcription-sentiment": {"nope": "1"}}}
    findings = _try_findings(tmp_path, make_module, block)
    assert any("dependency_outputs names '01-front-door', which isn't in the try set" in f for f in findings), findings
    assert any("names '06-transcription-sentiment' without dependency_params" in f for f in findings), findings
    assert any("reads 'nope', which 06-transcription-sentiment doesn't list in outputs" in f for f in findings), findings


def test_try_set_follows_required_dependencies_and_also_deploy():
    manifests = {
        "07": {"depends_on": [{"module": "06", "outputs": ["x"]}, {"module": "09", "outputs": ["x"], "optional": True}]},
        "06": {"depends_on": [{"module": "12", "outputs": ["x"]}]},
        "12": {"depends_on": []},
        "03": {"depends_on": [], "try": {"also_deploy": ["01"]}},
        "01": {"depends_on": [{"module": "08", "outputs": ["x"]}]},
        "08": {"depends_on": []},
    }
    assert check_manifests.try_set("07", manifests) == {"07", "06", "12"}
    assert check_manifests.try_set("03", manifests) == {"03", "01", "08"}


def test_require_try_flags_missing_block_and_driver(tmp_path, make_module):
    make_module(manifest={k: v for k, v in valid_manifest().items() if k != "try"})
    make_module(name="10-proactive-engagement", manifest=valid_manifest(id="10", name="proactive-engagement") | {"try": {}})
    modules = tmp_path / "modules"
    manifests = {m.name: check_manifests.load_yaml(m / "module.yaml") for m in modules.iterdir()}
    assert check_manifests.try_findings(manifests, modules, require=False) == []
    findings = check_manifests.try_findings(manifests, modules)          # REQUIRE_TRY is True
    assert any("08-ehr-data/module.yaml: missing the try block" in f for f in findings), findings
    assert any("10-proactive-engagement/module.yaml: try needs a driver unless journey_only" in f for f in findings), findings


def test_manifest_schema_rejects_unknown_try_field(tmp_path, make_module):
    make_module(manifest=valid_manifest() | {"try": {"drivr": "ehr.try_it"}})
    assert any("try" in f for f in check_manifests.check(tmp_path / "modules", shared_dir(tmp_path)))


# ------------------------------------------------------------------ doors in the README (00-standalone-modules Requirement 8)

def test_try_it_on_its_own_must_follow_try_it():
    assert "Try it on its own" in check_readmes.headings(TEMPLATE)
    misplaced = TEMPLATE.replace("## Try it on its own\n", "## TEMP\n").replace(
        "## Cost\n", "## Try it on its own\n").replace("## TEMP\n", "## Cost\n")
    assert any("out of order" in p for p in check_readmes.check_text(misplaced))


def test_try_it_on_its_own_required_with_require_doors():
    without = TEMPLATE.replace("## Try it on its own\n", "## Something else\n")
    assert check_readmes.check_text(without, require_doors=False) == []
    assert "missing section 'Try it on its own'" in check_readmes.check_text(without)   # REQUIRE_DOORS is True
    assert check_readmes.check_text(TEMPLATE) == []


def explore_readme(where: str) -> str:
    return f"# NN\n\n## What this demonstrates\n\nText.\n\n{where}\n\n**See it run:** _Recording to come: placeholder for the maintainers._\n\n## Architecture\n"


def test_explore_line_valid_link_passes(tmp_path):
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "main.tf").write_text(MEETING_TF)
    assert check_readmes.check_explore(explore_readme("**Where Genesys meets AWS:** [x](infra/main.tf#L1-L2)"), tmp_path) == []
    assert check_readmes.check_explore(explore_readme("**Where Genesys meets AWS:** [x](infra/main.tf#L1)"), tmp_path) == []
    assert check_readmes.check_explore(TEMPLATE, tmp_path, require_doors=True) == []


def test_explore_line_bad_range_flagged(tmp_path):
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "main.tf").write_text(MEETING_TF)
    problems = check_readmes.check_explore(explore_readme("**Where Genesys meets AWS:** [x](infra/main.tf#L2-L40)"), tmp_path)
    assert any("outside infra/main.tf (3 lines)" in p for p in problems), problems


def test_explore_line_range_without_meet_flagged(tmp_path):
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "main.tf").write_text(MEETING_TF)
    problems = check_readmes.check_explore(explore_readme("**Where Genesys meets AWS:** [x](infra/main.tf#L2-L3)"), tmp_path)
    assert any("don't hold the comment" in p for p in problems), problems


def test_explore_line_missing_file_or_link_flagged(tmp_path):
    problems = check_readmes.check_explore(explore_readme("**Where Genesys meets AWS:** [x](infra/none.tf#L1-L2)"), tmp_path)
    assert any("isn't a file in the module" in p for p in problems), problems
    problems = check_readmes.check_explore(explore_readme("**Where Genesys meets AWS:** [x](../README.md#L1)"), tmp_path)
    assert any("isn't a file in the module" in p for p in problems), problems
    problems = check_readmes.check_explore(explore_readme("**Where Genesys meets AWS:** in the handler"), tmp_path)
    assert any("needs a link" in p for p in problems), problems


def test_explore_lines_required_with_require_doors(tmp_path):
    bare = "# NN\n\n## What this demonstrates\n\nText.\n\n## Architecture\n\n**See it run:** wrong section\n"
    assert check_readmes.check_explore(bare, tmp_path, require_doors=False) == []
    problems = check_readmes.check_explore(bare, tmp_path)               # REQUIRE_DOORS is True
    assert any("no **Where Genesys meets AWS:** line" in p for p in problems)
    assert any("no **See it run:** line" in p for p in problems)
