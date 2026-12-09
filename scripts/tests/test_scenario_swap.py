"""Scenario swap check (eval E3): scripts/check_scenario_swap.py on small fixture modules and packs."""
from __future__ import annotations

import shutil

import pytest
import yaml

import check_scenario_swap as swap

needs_terraform = pytest.mark.skipif(shutil.which("terraform") is None, reason="terraform not installed")

ITEMS_VARIABLE = 'variable "items" {\n  type = list(string)\n}\n'


def make_pack(tmp_path, name: str, step: dict, terms: list[str] | None = None):
    pack = tmp_path / "journey" / name
    (pack / "steps").mkdir(parents=True)
    (pack / "pack.yaml").write_text(yaml.safe_dump({"name": name, "story_terms": terms or []}), encoding="utf-8")
    (pack / "steps" / "s.yaml").write_text(yaml.safe_dump(step), encoding="utf-8")
    return pack


def manifest(inputs: dict) -> dict:
    return {"parameters": ["deployment.name"], "scenario_inputs": inputs}


def run(tmp_path, folders, ran=None, use_terraform=False):
    def runner(module, values_file):
        if ran is not None:
            ran.append((module.name, values_file.name))
        return True, ""
    return swap.check(journey_dir=tmp_path / "journey", folders=folders, baseline="pack-a",
                      runner=runner, use_terraform=use_terraform)


def test_missing_required_key_is_a_finding(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {"items": ["x"]})
    make_pack(tmp_path, "pack-b", {"other": 1})
    module = make_module("20-test", manifest({"items": "steps/s.yaml#items"}))
    findings = run(tmp_path, [module]).findings
    assert len(findings) == 1
    assert "module 20-test, pack pack-b" in findings[0] and "'items'" in findings[0]


def test_optional_key_missing_is_fine(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {"items": ["x"]})
    make_pack(tmp_path, "pack-b", {"items": ["x"]})
    module = make_module("20-test", manifest({"items": "steps/s.yaml#items", "extra": "steps/s.yaml#extra?"}),
                         {"infra/variables.tf": ITEMS_VARIABLE})
    result = run(tmp_path, [module])
    assert result.findings == []
    assert any(line.startswith("pack pack-b:") and "differ from pack-a in none" in line for line in result.summary)


@needs_terraform
def test_wrong_type_is_a_finding(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {"items": ["x"]})
    make_pack(tmp_path, "pack-b", {"items": "x"})
    module = make_module("20-test", manifest({"items": "steps/s.yaml#items"}),
                         {"infra/variables.tf": ITEMS_VARIABLE, "tests/test_scenario_values.py": ""})
    findings = run(tmp_path, [module], use_terraform=True).findings
    assert len(findings) == 1
    assert "module 20-test, pack pack-b: terraform rejects the variables" in findings[0]
    assert "var.items" in findings[0]


@needs_terraform
def test_validation_reading_another_variable_is_checked(tmp_path, make_module):
    blocks = ITEMS_VARIABLE + ('variable "pick" {\n  type = string\n  validation {\n'
                               '    condition     = contains(var.items, var.pick)\n'
                               '    error_message = "pick must be one of items."\n  }\n}\n')
    make_pack(tmp_path, "pack-a", {"items": ["x"], "pick": "x"})
    make_pack(tmp_path, "pack-b", {"items": ["x"], "pick": "y"})
    module = make_module("20-test", manifest({"items": "steps/s.yaml#items", "pick": "steps/s.yaml#pick"}),
                         {"infra/variables.tf": blocks, "tests/test_scenario_values.py": ""})
    findings = run(tmp_path, [module], use_terraform=True).findings
    assert len(findings) == 1 and "pick must be one of items" in findings[0]


def test_differing_inputs_need_a_scenario_values_test(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {"items": ["x"]})
    make_pack(tmp_path, "pack-b", {"items": ["y"]})
    module = make_module("20-test", manifest({"items": "steps/s.yaml#items"}))
    ran: list = []
    findings = run(tmp_path, [module], ran).findings
    assert findings == ["module 20-test: inputs differ for pack pack-b, but tests/test_scenario_values.py is missing "
                        "(it must read SCENARIO_TFVARS)"]
    assert ran == []


def test_differing_inputs_run_the_module_tests_with_the_alternate_pack(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {"items": ["x"]})
    make_pack(tmp_path, "pack-b", {"items": ["y"]})
    same = make_module("21-same", {"parameters": ["deployment.name"]})
    module = make_module("20-test", manifest({"items": "steps/s.yaml#items"}), {"tests/test_scenario_values.py": ""})
    ran: list = []
    result = run(tmp_path, [module, same], ran)
    assert result.findings == []
    assert ran == [("20-test", "pack-b.20-test.auto.tfvars.json")]


def test_story_term_in_a_terraform_string_is_a_finding(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {}, terms=["parcel pickup"])
    module = make_module("20-test", {"parameters": ["deployment.name"]},
                         {"infra/main.tf": 'locals {\n  name = "Book a Parcel Pickup"\n}\n'})
    findings = run(tmp_path, [module]).findings
    assert findings == ['module 20-test: story term "parcel pickup" in infra/main.tf (belongs in the scenario pack)']


def test_story_term_only_in_docstrings_or_comments_is_fine(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {}, terms=["parcel pickup"])
    module = make_module("20-test", {"parameters": ["deployment.name"]}, {
        "infra/main.tf": '# Books a "parcel pickup" for the story.\nlocals {\n  name = var.label\n}\n',
        "src/app/handler.py": '"""Handles a parcel pickup."""\n\n\ndef run():\n    """Parcel pickup, as the pack words it."""\n'
                              '    # parcel pickup\n    return "ok"\n',
        "tests/test_x.py": 'WORD = "parcel pickup"\n',
    })
    assert run(tmp_path, [module]).findings == []


def test_story_term_in_python_code_is_a_finding(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {}, terms=["parcel pickup"])
    module = make_module("20-test", {"parameters": ["deployment.name"]},
                         {"src/app/handler.py": 'def run():\n    return f"Your parcel pickup is {1}"\n'})
    assert run(tmp_path, [module]).findings == [
        'module 20-test: story term "parcel pickup" in src/app/handler.py (belongs in the scenario pack)']


def test_genesys_api_path_is_not_story_text_but_other_strings_are(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {}, terms=["callback"])
    module = make_module("20-test", {"parameters": ["deployment.name"]}, {
        "src/app/driver.py": 'PATH = "/api/v2/conversations/callbacks"\nBODY = {"callbackNumbers": []}\n'
                             'HELP = "a waiting callback"\nKEY = "callbackRequested"\n'})
    assert run(tmp_path, [module]).findings == [
        'module 20-test: story term "callback" in src/app/driver.py (belongs in the scenario pack)']


def test_widget_media_type_value_is_not_story_text(tmp_path, make_module):
    make_pack(tmp_path, "pack-a", {}, terms=["callback"])
    module = make_module("20-test", {"parameters": ["deployment.name"]}, {
        "infra/genesys.tf": 'locals {\n  filter = var.x ? "call,callback" : "call"\n}\n'})
    assert run(tmp_path, [module]).findings == []
    other = make_module("21-test", {"parameters": ["deployment.name"]}, {
        "infra/genesys.tf": 'locals {\n  filter = "chat,callback"\n}\n'})
    assert run(tmp_path, [other]).findings == [
        'module 21-test: story term "callback" in infra/genesys.tf (belongs in the scenario pack)']


def test_data_actions_follow_the_optional_variables():
    main_tf = ('locals {\n  read_operations = concat(\n    ["a", "b"],\n    var.opt == null ? [] : ["c"],\n  )\n'
               '  write_operations = concat(\n    ["d"],\n  )\n}\n')
    assert swap.data_action_operations(main_tf, {}) == ({"a", "b", "d"}, [])
    assert swap.data_action_operations(main_tf, {"opt": {}}) == ({"a", "b", "c", "d"}, [])
