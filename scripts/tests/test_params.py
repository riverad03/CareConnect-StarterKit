"""Tests for scripts/params.py (00-foundations Requirement 1)."""

from __future__ import annotations

import copy
import json

import pytest
import yaml

import params
from _common import REPO_ROOT, load_yaml
from conftest import valid_manifest

EXAMPLE = load_yaml(REPO_ROOT / "params" / "example.yaml")


def minimal() -> dict:
    return {
        "deployment": {"name": "demo"},
        "aws": {"region": "us-east-1"},
        "genesys": {"region": "us-east-1", "oauth_secret_name": "careconnect/demo/genesys-oauth"},
    }


def test_example_file_is_valid():  # 1.1
    assert params.validate(EXAMPLE) == []


def test_minimal_file_is_valid_and_defaults_apply():  # 1.2
    assert params.validate(minimal()) == []
    resolved = params.apply_defaults(params.load_json(params.SCHEMA_PATH), minimal())
    assert resolved["ehr"]["backend"] == "dynamodb"
    assert resolved["adapters"]["navigator"] == "architect_inbound_flow"
    assert resolved["connectors"]["servicenow"]["enabled"] is False
    assert resolved["channels"]["reminder"] == "open_messaging"


@pytest.mark.parametrize(
    "mutate, expected_path",
    [
        (lambda p: p["deployment"].update(name="Bad Name"), "deployment.name"),
        (lambda p: p["aws"].update(region="nowhere"), "aws.region"),
        (lambda p: p["aws"].update(account_id="12345"), "aws.account_id"),
        (lambda p: p.update(ehr={"backend": "oracle"}), "ehr.backend"),
        (lambda p: p.update(unexpected=True), "(root)"),
        (lambda p: p["genesys"].pop("oauth_secret_name"), "genesys"),
    ],
)
def test_schema_violations_report_field_path(mutate, expected_path):  # 1.3
    data = minimal()
    mutate(data)
    findings = params.validate(data)
    assert findings, "expected a finding"
    assert any(f.startswith(expected_path) for f in findings), findings


def test_secret_value_is_rejected_without_echoing_it():  # 1.4
    data = minimal()
    fake_key = "AKIA" + "ABCDEFGHIJKLMNOP"  # assembled so the scanner doesn't flag this test
    data["genesys"]["oauth_secret_name"] = fake_key
    findings = params.validate(data)
    assert any(f.startswith("genesys.oauth_secret_name: looks like a secret") for f in findings)
    assert not any(fake_key in f for f in findings)


def test_schema_errors_dont_echo_values():  # 1.4
    data = minimal()
    data["deployment"]["name"] = "SENSITIVE VALUE"
    findings = params.validate(data)
    assert not any("SENSITIVE VALUE" in f for f in findings)


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda p: p.update(adapters={"navigator": "navigator"}), "adapters.navigator: 'navigator' is not available in v1"),
        (lambda p: p.update(adapters={"ava_a2a": "native_a2a"}), "adapters.ava_a2a: 'native_a2a' is not available in v1"),
    ],
)
def test_unbuilt_paths_are_rejected(mutate, expected):  # 1.6
    data = minimal()
    mutate(data)
    findings = params.validate(data)
    assert any(f.startswith(expected) for f in findings), findings


def test_unbuilt_connector_is_rejected():  # 1.6
    capabilities = load_yaml(params.CAPABILITIES_PATH)
    capabilities["connectors"]["built"] = [c for c in capabilities["connectors"]["built"] if c != "servicenow"]
    data = minimal()
    data["connectors"] = {"servicenow": {"enabled": True}}
    findings = params.validate(data, capabilities=capabilities)
    assert any(f.startswith("connectors.servicenow.enabled") for f in findings)


def test_insights_lakehouse_source_is_refused_until_built():  # module 11
    data = minimal()
    data["insights"] = {"source": "lakehouse"}
    assert any(f.startswith("insights.source: 'lakehouse' is not built yet") for f in params.validate(data))


def test_insights_defaults_are_valid():
    data = minimal()
    data["insights"] = {"source": "details_jobs", "schedule": "rate(30 minutes)", "lookback_hours": 6}
    assert params.validate(data) == []
    data["insights"] = {"schedule": "every hour"}
    assert any("insights.schedule" in f for f in params.validate(data))


def test_servicenow_connector_is_built():  # Slice 5
    data = minimal()
    data["connectors"] = {"servicenow": {"enabled": True, "table": "incident"}}
    assert params.validate(data) == []


HAPI = "https://hapi.fhir.org/baseR4"


@pytest.mark.parametrize(
    "ehr, external, expected",
    [
        ({"backend": "healthlake"}, {}, None),
        ({"backend": "external_fhir"}, {"enabled": True, "base_url": HAPI}, None),
        ({"backend": "external_fhir"}, {"enabled": True}, "ehr.backend: external_fhir needs"),
        ({"backend": "external_fhir"}, {"base_url": HAPI}, "ehr.backend: external_fhir needs"),
        ({"backend": "dynamodb"}, {"base_url": HAPI}, "connectors.external_fhir.base_url: set"),
    ],
)
def test_ehr_backend_rules(ehr, external, expected):  # 08 Slice 2
    data = minimal()
    data.update(ehr=ehr, connectors={"external_fhir": external})
    findings = params.validate(data)
    if expected is None:
        assert findings == []
    else:
        assert any(f.startswith(expected) for f in findings), findings


def test_to_tfvars_includes_only_manifest_parameters(make_module):  # 1.5
    module_dir = make_module(manifest=valid_manifest(parameters=["deployment.name", "aws.region", "aws.account_id", "adapters"]))
    tfvars = params.to_tfvars(copy.deepcopy(EXAMPLE), module_dir)
    assert tfvars["deployment_name"] == "demo"
    assert tfvars["aws_region"] == "us-east-1"
    assert "aws_account_id" not in tfvars  # null values are left to Terraform defaults
    assert tfvars["adapters_navigator"] == "architect_inbound_flow"
    assert "genesys_region" not in tfvars
    assert "genesys_oauth_secret_name" not in tfvars


def test_to_tfvars_unknown_parameter_fails(make_module):  # 1.5
    module_dir = make_module(manifest=valid_manifest(parameters=["aws.nope"]))
    with pytest.raises(KeyError):
        params.to_tfvars(minimal(), module_dir)


def test_cli_to_tfvars_writes_file(tmp_path, make_module):  # 1.5
    module_dir = make_module(manifest=valid_manifest())
    params_file = tmp_path / "p.yaml"
    params_file.write_text(yaml.safe_dump(minimal()), encoding="utf-8")
    code = params.main(["to-tfvars", str(params_file), "--module", module_dir.name, "--modules-dir", str(module_dir.parent)])
    assert code == 0
    written = json.loads((module_dir / "infra" / params.TFVARS_NAME).read_text())
    assert written == {"deployment_name": "demo", "aws_region": "us-east-1"}


def test_cli_invalid_file_exits_1(tmp_path):  # 1.3
    params_file = tmp_path / "p.yaml"
    params_file.write_text("deployment: {name: demo}\n", encoding="utf-8")
    assert params.main(["validate", str(params_file)]) == 1


def test_cli_missing_file_exits_2(tmp_path):
    assert params.main(["validate", str(tmp_path / "missing.yaml")]) == 2


# ------------------------------------------------------------------ 08-ehr-data additions

def test_org_id_accepted_and_validated():
    data = minimal()
    data["genesys"]["org_id"] = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"
    assert params.validate(data) == []
    data["genesys"]["org_id"] = "not-a-uuid"
    assert any(f.startswith("genesys.org_id") for f in params.validate(data))


def make_pack(tmp_path, name="story"):
    pack = tmp_path / "journey" / name
    (pack / "steps").mkdir(parents=True)
    (pack / "steps" / "1.yaml").write_text(
        yaml.safe_dump({"verification": {"primary_factors": ["family_name", "birth_date"], "max_attempts": 2}}),
        encoding="utf-8",
    )
    return pack


def test_to_tfvars_resolves_scenario_inputs(tmp_path, make_module):
    make_pack(tmp_path)
    module_dir = make_module(manifest=valid_manifest(scenario_inputs={"verification": "steps/1.yaml#verification"}))
    data = minimal()
    data["scenario"] = {"pack": "story"}
    tfvars = params.to_tfvars(data, module_dir, journey_dir=tmp_path / "journey")
    assert tfvars["verification"] == {"primary_factors": ["family_name", "birth_date"], "max_attempts": 2}


def test_optional_scenario_input_left_out_by_the_pack_is_skipped(tmp_path, make_module):
    make_pack(tmp_path)
    module_dir = make_module(manifest=valid_manifest(scenario_inputs={
        "verification": "steps/1.yaml#verification",
        "extra": "steps/1.yaml#extra?",
        "deep": "steps/1.yaml#verification.nope.deeper?",
    }))
    data = minimal()
    data["scenario"] = {"pack": "story"}
    tfvars = params.to_tfvars(data, module_dir, journey_dir=tmp_path / "journey")
    assert "extra" not in tfvars and "deep" not in tfvars
    assert "verification" in tfvars


def test_optional_scenario_input_present_is_resolved(tmp_path, make_module):
    make_pack(tmp_path)
    module_dir = make_module(manifest=valid_manifest(scenario_inputs={"attempts": "steps/1.yaml#verification.max_attempts?"}))
    data = minimal()
    data["scenario"] = {"pack": "story"}
    assert params.to_tfvars(data, module_dir, journey_dir=tmp_path / "journey")["attempts"] == 2


def test_optional_scenario_input_with_null_node_is_skipped(tmp_path, make_module):
    pack = make_pack(tmp_path)
    (pack / "steps" / "2.yaml").write_text(yaml.safe_dump({"block": None}), encoding="utf-8")
    module_dir = make_module(manifest=valid_manifest(scenario_inputs={"block": "steps/2.yaml#block.inner?"}))
    data = minimal()
    data["scenario"] = {"pack": "story"}
    assert "block" not in params.to_tfvars(data, module_dir, journey_dir=tmp_path / "journey")


def test_optional_scenario_input_still_needs_the_file(tmp_path, make_module):
    make_pack(tmp_path)
    module_dir = make_module(manifest=valid_manifest(scenario_inputs={"extra": "steps/missing.yaml#extra?"}))
    data = minimal()
    data["scenario"] = {"pack": "story"}
    with pytest.raises(KeyError, match="not found in pack"):
        params.to_tfvars(data, module_dir, journey_dir=tmp_path / "journey")


def test_required_scenario_input_missing_key_message_unchanged(tmp_path, make_module):
    make_pack(tmp_path)
    module_dir = make_module(manifest=valid_manifest(scenario_inputs={"extra": "steps/1.yaml#extra"}))
    data = minimal()
    data["scenario"] = {"pack": "story"}
    with pytest.raises(KeyError, match="scenario input 'extra': key 'extra' not found in steps/1.yaml"):
        params.to_tfvars(data, module_dir, journey_dir=tmp_path / "journey")


@pytest.mark.parametrize(
    "ref, message",
    [
        ("steps/missing.yaml#verification", "not found in pack"),
        ("steps/1.yaml#nope", "key 'nope' not found"),
        ("../other.yaml#x", "outside the scenario pack"),
    ],
)
def test_scenario_input_errors(tmp_path, make_module, ref, message):
    make_pack(tmp_path)
    module_dir = make_module(manifest=valid_manifest(scenario_inputs={"verification": ref}))
    data = minimal()
    data["scenario"] = {"pack": "story"}
    with pytest.raises(KeyError, match=message):
        params.to_tfvars(data, module_dir, journey_dir=tmp_path / "journey")


def test_scenario_inputs_need_existing_pack(tmp_path, make_module):
    module_dir = make_module(manifest=valid_manifest(scenario_inputs={"verification": "steps/1.yaml#verification"}))
    with pytest.raises(KeyError, match="not found under journey"):
        params.to_tfvars(minimal(), module_dir, journey_dir=tmp_path / "journey")
# --------------------------------------------------------------------------- evidence investigation (module 04)
def test_investigation_is_on_by_default():
    resolved = params.apply_defaults(params.load_json(params.SCHEMA_PATH), minimal())
    assert resolved["investigation"] == {"enabled": True, "admit_new_requests": True, "verifier_enabled": False, "live_connectors_enabled": False,
                                         "reviewer_user_id": None, "panel_member_ids": [], "manage_reviewer_role": True, "reviewer_role_import_id": None, "model_id": None, "monthly_budget_usd": None, "budget_alert_email": None, "bridge_warmup_minutes": None, "caps": {"tool_calls": 14, "model_turns": 10, "seconds": 45, "tokens": 70000}}
@pytest.mark.parametrize("ids,ok", [([], True), (["dece118a-3a6a-4082-acf2-f72dc4676e4e"], True), (["not-a-uuid"], False),
                                    (["dece118a-3a6a-4082-acf2-f72dc4676e4e"] * 2, False), ("dece118a-3a6a-4082-acf2-f72dc4676e4e", False)])
def test_panel_member_ids_are_a_list_of_unique_user_ids(ids, ok):
    data = minimal()
    data["investigation"] = {"panel_member_ids": ids}
    assert (params.validate(data) == []) is ok
def test_panel_member_ids_reach_module_04_as_a_terraform_variable():
    data = minimal()
    data["investigation"] = {"panel_member_ids": ["dece118a-3a6a-4082-acf2-f72dc4676e4e"]}
    tfvars = params.to_tfvars(data, params.REPO_ROOT / "modules" / "04-multi-agent")
    assert tfvars["investigation_panel_member_ids"] == ["dece118a-3a6a-4082-acf2-f72dc4676e4e"]
@pytest.mark.parametrize("section,ok", [
    ({}, True), ({"monthly_budget_usd": 25, "budget_alert_email": "team@example.com"}, True),
    ({"monthly_budget_usd": 0, "budget_alert_email": "team@example.com"}, False), ({"monthly_budget_usd": -5, "budget_alert_email": "team@example.com"}, False),
    ({"monthly_budget_usd": 25, "budget_alert_email": "not-an-email"}, False)])
def test_the_investigation_budget_keys_are_validated(section, ok):
    data = minimal()
    data["investigation"] = section
    assert (params.validate(data) == []) is ok
def test_the_investigation_budget_needs_both_keys_and_the_feature_on():
    for section in ({"monthly_budget_usd": 25}, {"budget_alert_email": "team@example.com"},
                    {"enabled": False, "monthly_budget_usd": 25, "budget_alert_email": "team@example.com"}):
        data = minimal()
        data["investigation"] = section
        assert any("budget" in f for f in params.validate(data)), section
def test_the_investigation_budget_keys_reach_module_04_only_when_set():
    data = minimal()
    assert "investigation_monthly_budget_usd" not in params.to_tfvars(data, params.REPO_ROOT / "modules" / "04-multi-agent")
    data["investigation"] = {"monthly_budget_usd": 25, "budget_alert_email": "team@example.com"}
    tfvars = params.to_tfvars(data, params.REPO_ROOT / "modules" / "04-multi-agent")
    assert tfvars["investigation_monthly_budget_usd"] == 25 and tfvars["investigation_budget_alert_email"] == "team@example.com"
@pytest.mark.parametrize("value,ok", [(None, True), (5, True), (1, True), (60, True), (0, False), (61, False), (2.5, False), ("5", False)])
def test_the_bridge_warmup_minutes_key_is_validated(value, ok):
    data = minimal()
    data["investigation"] = {"bridge_warmup_minutes": value}
    assert (params.validate(data) == []) is ok
def test_the_bridge_warmup_needs_the_feature_on():
    data = minimal()
    data["investigation"] = {"enabled": False, "bridge_warmup_minutes": 5}
    assert any("bridge_warmup_minutes" in f for f in params.validate(data))
def test_the_bridge_warmup_reaches_module_04_only_when_set():
    data = minimal()
    assert "investigation_bridge_warmup_minutes" not in params.to_tfvars(data, params.REPO_ROOT / "modules" / "04-multi-agent")
    data["investigation"] = {"bridge_warmup_minutes": 5}
    assert params.to_tfvars(data, params.REPO_ROOT / "modules" / "04-multi-agent")["investigation_bridge_warmup_minutes"] == 5
def test_investigation_example_section_matches_the_defaults():
    resolved = params.apply_defaults(params.load_json(params.SCHEMA_PATH), minimal())
    assert EXAMPLE["investigation"] == resolved["investigation"]
@pytest.mark.parametrize("section", [
    {"enabled": True},
    {"enabled": True, "verifier_enabled": True},
    {"enabled": True, "caps": {"tool_calls": 20, "model_turns": 10, "seconds": 120, "tokens": 200000}},
    {"enabled": True, "caps": {"tool_calls": 1, "model_turns": 1, "seconds": 5, "tokens": 1000}},
])
def test_investigation_valid_settings(section):
    data = minimal()
    data["investigation"] = section
    capabilities = params.load_yaml(params.CAPABILITIES_PATH)
    capabilities["investigation"]["deploy_built"] = True            # these settings are valid once the feature can be deployed
    assert params.validate(data, capabilities=capabilities) == []
@pytest.mark.parametrize("section", [{"enabled": True}, {"enabled": True, "verifier_enabled": True}])
def test_investigation_cannot_be_turned_on_until_its_infrastructure_is_built(section):
    data = minimal()
    data["investigation"] = section
    capabilities = params.load_yaml(params.CAPABILITIES_PATH)
    capabilities["investigation"]["deploy_built"] = False           # the gate itself, whatever capabilities.yaml says today
    findings = params.validate(data, capabilities=capabilities)
    assert any("investigation.enabled: this version doesn't list the feature's infrastructure as built" in f for f in findings)
def test_investigation_off_is_always_valid():
    data = minimal()
    data["investigation"] = {"enabled": False, "caps": {"tool_calls": 3}}
    assert params.validate(data) == []
@pytest.mark.parametrize("section,path", [
    ({"caps": {"tool_calls": 0}}, "investigation.caps.tool_calls"),
    ({"caps": {"tool_calls": 21}}, "investigation.caps.tool_calls"),
    ({"caps": {"model_turns": 17}}, "investigation.caps.model_turns"),
    ({"caps": {"seconds": 4}}, "investigation.caps.seconds"),
    ({"caps": {"seconds": 121}}, "investigation.caps.seconds"),
    ({"caps": {"tokens": 999}}, "investigation.caps.tokens"),
    ({"caps": {"tool_calls": "six"}}, "investigation.caps.tool_calls"),
    ({"enabled": "yes"}, "investigation.enabled"),
    ({"unlimited": True}, "investigation"),
])
def test_investigation_bad_settings_name_the_field(section, path):
    data = minimal()
    data["investigation"] = section
    findings = params.validate(data)
    assert findings and any(f.startswith(path) for f in findings)
@pytest.mark.parametrize("name", ["verifier_enabled", "live_connectors_enabled"])
def test_investigation_options_need_investigation_enabled(name):
    data = minimal()
    data["investigation"] = {"enabled": False, name: True}          # on by default, so turn it off to test the rule
    assert any(f"investigation.{name}: needs investigation.enabled" in f for f in params.validate(data))
def test_investigation_live_connectors_are_refused_until_built():
    data = minimal()
    data["investigation"] = {"enabled": True, "live_connectors_enabled": True}
    capabilities = params.load_yaml(params.CAPABILITIES_PATH)
    capabilities["investigation"]["live_connectors_built"] = False   # the gate itself, whatever capabilities.yaml says today
    findings = params.validate(data, capabilities=capabilities)
    assert any("live_connectors_enabled: this version doesn't list the AgentCore Gateway documents target as built" in f for f in findings)
def test_investigation_live_connectors_allowed_once_built():
    data = minimal()
    data["investigation"] = {"enabled": True, "live_connectors_enabled": True}
    capabilities = params.load_yaml(params.CAPABILITIES_PATH)
    capabilities["investigation"]["live_connectors_built"] = True
    capabilities["investigation"]["deploy_built"] = True
    assert params.validate(data, capabilities=capabilities) == []
def test_investigation_reaches_module_04_as_terraform_variables():
    tfvars = params.to_tfvars(copy.deepcopy(EXAMPLE), REPO_ROOT / "modules" / "04-multi-agent")
    assert {k: v for k, v in tfvars.items() if k.startswith("investigation_") and k != "investigation_scenario"} == {
        "investigation_enabled": True, "investigation_admit_new_requests": True, "investigation_verifier_enabled": False,
        "investigation_live_connectors_enabled": False, "investigation_panel_member_ids": [], "investigation_manage_reviewer_role": True,
        "investigation_caps_tool_calls": 14,
        "investigation_caps_model_turns": 10, "investigation_caps_seconds": 45, "investigation_caps_tokens": 70000}
    # The pack's story values travel under a different name, so they can't collide with the flags.
    assert "criteria" in tfvars["investigation_scenario"]

@pytest.mark.parametrize("value", ["not-a-uuid", "PATIENT-1234", 5, "11111111-2222-4333-8444-55555555555", "11111111-2222-4333-8444-5555555555555", "11111111-2222-4333-8444-55555555555G"])
def test_investigation_reviewer_must_be_a_genesys_user_id_or_null(value):
    data = minimal()
    data["investigation"] = {"reviewer_user_id": value}
    assert any("investigation.reviewer_user_id" in f for f in params.validate(data))
def test_investigation_reviewer_accepts_a_user_id_and_null():
    for value in ("11111111-2222-4333-8444-555555555555", None):
        data = minimal()
        data["investigation"] = {"reviewer_user_id": value}
        assert params.validate(data) == []

def test_investigation_needs_no_reviewer_user_id():
    data = minimal()
    data["investigation"] = {"enabled": True}
    assert params.validate(data) == []
def test_investigation_admissions_can_be_turned_off_to_drain():
    data = minimal()
    data["investigation"] = {"admit_new_requests": False}
    assert params.validate(data) == []
@pytest.mark.parametrize("value", ["no", 0, None])
def test_investigation_admit_new_requests_must_be_a_boolean(value):
    data = minimal()
    data["investigation"] = {"admit_new_requests": value}
    assert any("investigation.admit_new_requests" in f for f in params.validate(data))

def test_investigation_model_defaults_to_ai_model_and_takes_a_model_id():
    for value in (None, "us.anthropic.claude-sonnet-4-5-20250929-v1:0"):
        data = minimal()
        data["investigation"] = {"model_id": value}
        assert params.validate(data) == []
    data = minimal()
    data["investigation"] = {"model_id": "Not A Model!"}
    assert any("investigation.model_id" in f for f in params.validate(data))
def test_module_04_gets_the_packs_escalation_queue_through_its_investigation_scenario_input():
    """The queue key travels with the other pack values: module.yaml's scenario input, then params.py's to-tfvars. No story word in the module."""
    module_dir = REPO_ROOT / "modules" / "04-multi-agent"
    tfvars = params.to_tfvars(copy.deepcopy(EXAMPLE), module_dir)
    queue = tfvars["investigation_scenario"]["escalation"]["queue"]
    pack = REPO_ROOT / "journey" / EXAMPLE.get("scenario", {}).get("pack", "careconnect-health")
    assert queue in {q["id"] for q in load_yaml(pack / "organization.yaml")["queues"]}      # a queue module 01 creates from the same pack
    assert queue == load_yaml(pack / "steps" / "3-multi-agent.yaml")["investigation"]["escalation"]["queue"]
def test_the_labs_pack_names_a_queue_module_01_creates_and_routes_the_handoff_to_it():
    pack = REPO_ROOT / "journey" / "careconnect-labs"
    queue = load_yaml(pack / "steps" / "3-multi-agent.yaml")["investigation"]["escalation"]["queue"]
    assert queue in {q["id"] for q in load_yaml(pack / "organization.yaml")["queues"]}
    routes = load_yaml(pack / "steps" / "2-self-service.yaml")["self_service"]["handoff_routes"]
    assert routes["prior_auth_review"] == queue

ROLE_ID = "7c5ccd3f-7d74-48e0-9a22-da39d9bb8d3e"       # made up for the test
def test_the_role_import_id_reaches_module_04_only_when_set_and_needs_the_managed_role():
    data = copy.deepcopy(EXAMPLE)
    data["investigation"]["reviewer_role_import_id"] = ROLE_ID
    assert params.to_tfvars(data, REPO_ROOT / "modules" / "04-multi-agent")["investigation_reviewer_role_import_id"] == ROLE_ID
    assert params.validate(data) == []
    data["investigation"]["manage_reviewer_role"] = False
    assert any("reviewer_role_import_id" in f for f in params.validate(data))
    data["investigation"] = {"reviewer_role_import_id": "not-a-uuid"}
    assert any("investigation.reviewer_role_import_id" in f for f in params.validate(data))
