"""Tests for scripts/try.py: try sets, skipping deployed modules, the dependency_params stop, --plan,
the y/N prompt and the driver inputs written from the pack. No AWS, no subprocess."""
from __future__ import annotations
import argparse
import importlib
import json
from pathlib import Path
import pytest
import yaml
from _common import REPO_ROOT
try_tool = importlib.import_module("try")
MANIFESTS = try_tool.load_manifests()
EXAMPLE = REPO_ROOT / "params" / "example.yaml"
GENESYS_ENV = {"GENESYSCLOUD_OAUTHCLIENT_ID": "x", "GENESYSCLOUD_OAUTHCLIENT_SECRET": "y", "GENESYSCLOUD_REGION": "us-west-2"}
TRY_SETS = {
    "01-front-door": ["08", "01"],
    "02-event-streaming": ["12", "02"],
    "03-agentic-self-service": ["12", "08", "03", "01"],
    "04-multi-agent": ["12", "08", "04"],
    "05-orchestration": ["12", "05"],
    "06-transcription-sentiment": ["12", "06"],
    "07-agent-assist": ["12", "06", "07"],
    "08-ehr-data": ["08"],
    "09-agent-app": ["12", "09"],
    "10-proactive-engagement": ["12", "08", "01", "02", "10"],
    "11-lakehouse-analytics": ["12", "11"],
    "12-governance": ["12"],
}
@pytest.mark.parametrize("module,expected", sorted(TRY_SETS.items()))
def test_try_set_for_every_module(module, expected):
    assert [m[:2] for m in try_tool.try_set(module, MANIFESTS)] == expected
def test_every_module_has_a_try_set():
    assert set(TRY_SETS) == set(MANIFESTS)
class FakeSsm:
    class exceptions:  # noqa: N801 - boto3 names
        class ParameterNotFound(Exception):
            pass
    def __init__(self, deployed: set[str], outputs: dict[str, str]):
        self.deployed = deployed
        self.outputs = outputs
        self.paths = []
    def get_parameters_by_path(self, Path, MaxResults):  # noqa: N803 - boto3 names
        self.paths.append(Path)
        module = Path.rsplit("/", 1)[-1]
        return {"Parameters": [{"Name": f"{Path}/x", "Value": "v"}] if module in self.deployed else []}
    def get_parameter(self, Name):  # noqa: N803 - boto3 names
        if Name not in self.outputs:
            raise self.exceptions.ParameterNotFound()
        return {"Parameter": {"Name": Name, "Value": self.outputs[Name]}}
class FakeSession:
    def __init__(self, deployed=(), outputs=None):
        self.ssm = FakeSsm(set(deployed), outputs or {})
    def client(self, name):
        assert name == "ssm"
        return self.ssm
class NoCredentials:
    def client(self, name):
        raise RuntimeError("NoCredentialsError")
def write_params(tmp_path: Path, **changes) -> Path:
    params = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    for dotted, value in changes.items():
        section, key = dotted.split("__")
        params[section][key] = value
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(params), encoding="utf-8")
    return path
def args(module, params, plan=False, yes_to=None):
    return argparse.Namespace(module=module, params=params, plan=plan, yes_to=yes_to)
class Recorder:
    def __init__(self, code=0):
        self.steps = []
        self.code = code
    def __call__(self, step):
        self.steps.append(step)
        return self.code
def test_deployed_modules_are_skipped(tmp_path):
    lines, runner = [], Recorder()
    session = FakeSession(deployed={"12-governance"})
    code = try_tool.run(args("06-transcription-sentiment", write_params(tmp_path)), session=session, runner=runner,
                        ask=lambda _: "y", out=lines.append, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 0
    assert any("12-governance: already deployed" in line for line in lines)
    applied = {s.argv[-1] for s in runner.steps if s.argv[:2] == ["uv", "run"] and "to-tfvars" in s.argv}
    assert applied == {"06-transcription-sentiment"}
    assert session.ssm.paths == ["/careconnect/demo/12-governance", "/careconnect/demo/06-transcription-sentiment"]
def test_dependency_params_stop_prints_the_yaml(tmp_path):
    lines, runner = [], Recorder()
    code = try_tool.run(args("07-agent-assist", write_params(tmp_path)), session=FakeSession(), runner=runner,
                        ask=lambda _: "y", out=lines.append, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 1
    assert runner.steps == []
    text = "\n".join(lines)
    assert "06-transcription-sentiment needs transcription.genesys_events: false" in text
    assert "    transcription:\n      genesys_events: false" in text
def test_dependency_params_ignored_when_the_dependency_is_deployed(tmp_path):
    lines = []
    code = try_tool.run(args("07-agent-assist", write_params(tmp_path)),
                        session=FakeSession(deployed={"12-governance", "06-transcription-sentiment"}),
                        runner=Recorder(), ask=lambda _: "y", out=lines.append, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 0
    assert not any("needs transcription" in line for line in lines)
def test_dependency_params_satisfied(tmp_path):
    path = write_params(tmp_path, transcription__genesys_events=False)
    lines = []
    code = try_tool.run(args("07-agent-assist", path), session=FakeSession(), runner=Recorder(),
                        ask=lambda _: "y", out=lines.append, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 0
WRITES = "/careconnect/demo/08-ehr-data/write_operations_enabled"
FOUNDATION = {"12-governance", "08-ehr-data"}
def test_03_needs_08_write_actions_on_a_fresh_deploy(tmp_path):
    lines, runner = [], Recorder()
    code = try_tool.run(args("03-agentic-self-service", write_params(tmp_path)), session=FakeSession(), runner=runner,
                        ask=lambda _: "y", out=lines.append, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 1 and runner.steps == []
    text = "\n".join(lines)
    assert "08-ehr-data needs ehr.write_operations: true, ehr.secure_write_actions: false" in text
    assert "    ehr:\n      secure_write_actions: false\n      write_operations: true" in text
@pytest.mark.parametrize("published", ["false", None])
def test_deployed_08_without_write_actions_stops_with_the_reapply_steps(tmp_path, published):
    outputs = {} if published is None else {WRITES: published}
    lines, runner = [], Recorder()
    code = try_tool.run(args("03-agentic-self-service", write_params(tmp_path)),
                        session=FakeSession(deployed=FOUNDATION, outputs=outputs), runner=runner,
                        ask=lambda _: "y", out=lines.append, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 1 and runner.steps == []
    text = "\n".join(lines)
    assert ("08-ehr-data is deployed for 'demo' without the settings 03-agentic-self-service needs "
            "(output write_operations_enabled)") in text
    assert "    ehr:\n      secure_write_actions: false\n      write_operations: true" in text
    assert "uv run scripts/params.py to-tfvars" in text and "--module 08-ehr-data" in text
    assert "terraform -chdir=modules/08-ehr-data/infra apply" in text
    assert "load_ehr" not in text and "then run scripts/try.py again" in text
def test_deployed_08_with_write_actions_goes_on(tmp_path):
    path = write_params(tmp_path, ehr__write_operations=True, ehr__secure_write_actions=False)
    lines, runner = [], Recorder()
    code = try_tool.run(args("03-agentic-self-service", path),
                        session=FakeSession(deployed=FOUNDATION, outputs={WRITES: "true"}), runner=runner,
                        ask=lambda _: "y", out=lines.append, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 0
    assert {s.argv[-1] for s in runner.steps if "to-tfvars" in s.argv} == {"03-agentic-self-service", "01-front-door"}
def test_plan_reports_a_mismatched_dependency_and_runs_nothing(tmp_path):
    lines = []
    code = try_tool.run(args("03-agentic-self-service", write_params(tmp_path), plan=True),
                        session=FakeSession(deployed=FOUNDATION, outputs={WRITES: "false"}),
                        ask=lambda _: pytest.fail("--plan asked"), out=lines.append, env={}, manifests=MANIFESTS)
    assert code == 0
    assert any("08-ehr-data is deployed for 'demo' without the settings" in line for line in lines)
    assert "plan only: nothing was run" in lines
def test_plan_runs_nothing_and_works_without_credentials(tmp_path, monkeypatch):
    def no_subprocess(*a, **k):
        raise AssertionError("--plan ran a command")
    monkeypatch.setattr(try_tool.subprocess, "run", no_subprocess)
    lines = []
    code = try_tool.run(args("07-agent-assist", write_params(tmp_path), plan=True), session=NoCredentials(),
                        ask=lambda _: pytest.fail("--plan asked"), out=lines.append, env={}, manifests=MANIFESTS)
    assert code == 0
    text = "\n".join(lines)
    assert "try set for 07-agent-assist: 12-governance, 06-transcription-sentiment, 07-agent-assist" in text
    assert "skipped the SSM check" in text
    assert "transcription.genesys_events: false" in text
    assert "terraform -chdir=modules/07-agent-assist/infra apply" in text
    assert "python -m assist.try_it --deployment demo" in text
    assert "plan only: nothing was run" in text
def test_without_credentials_a_real_run_stops(tmp_path):
    lines = []
    code = try_tool.run(args("12-governance", write_params(tmp_path)), session=NoCredentials(), runner=Recorder(),
                        ask=lambda _: "y", out=lines.append, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 1
def test_no_stops_before_the_module(tmp_path):
    lines, runner = [], Recorder()
    answers = iter(["y", "n"])
    code = try_tool.run(args("06-transcription-sentiment", write_params(tmp_path)), session=FakeSession(),
                        runner=runner, ask=lambda _: next(answers), out=lines.append, env=GENESYS_ENV,
                        manifests=MANIFESTS)
    assert code == 1
    assert {s.argv[-1] for s in runner.steps if "to-tfvars" in s.argv} == {"12-governance"}
    assert "stopped before 06-transcription-sentiment: nothing more applied" in lines
def test_empty_answer_is_no(tmp_path):
    runner = Recorder()
    code = try_tool.run(args("12-governance", write_params(tmp_path)), session=FakeSession(), runner=runner,
                        ask=lambda _: "", out=lambda _: None, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 1 and runner.steps == []
def test_genesys_credentials_are_required(tmp_path):
    lines, runner = [], Recorder()
    code = try_tool.run(args("12-governance", write_params(tmp_path)), session=FakeSession(), runner=runner,
                        ask=lambda _: "y", out=lines.append, env={}, manifests=MANIFESTS)
    assert code == 1 and runner.steps == []
    assert any("source scripts/genesys_env.sh careconnect/demo/genesys-oauth" in line for line in lines)
def test_invalid_params_stop_first(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("deployment: {name: Bad Name}\n", encoding="utf-8")
    lines = []
    code = try_tool.run(args("12-governance", path), session=FakeSession(), runner=Recorder(),
                        ask=lambda _: "y", out=lines.append, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 1
    assert "invalid parameters" in lines[0]
def test_a_failed_command_stops(tmp_path):
    runner = Recorder(code=1)
    code = try_tool.run(args("12-governance", write_params(tmp_path)), session=FakeSession(), runner=runner,
                        ask=lambda _: "y", out=lambda _: None, env=GENESYS_ENV, manifests=MANIFESTS)
    assert code == 1 and len(runner.steps) == 1
def test_commands_include_pre_and_post_steps(tmp_path):
    params = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    shown = {m: [s.show() for s in try_tool.commands(m, Path("params/x.yaml"), params)]
             for m in ("12-governance", "08-ehr-data", "04-multi-agent", "09-agent-app")}
    assert "governance.set_secret" in shown["12-governance"][-1] and "--from-env" in shown["12-governance"][-1]
    assert shown["08-ehr-data"][-1] == "uv run scripts/load_ehr.py params/x.yaml"
    assert "src/build_agent.py" in shown["04-multi-agent"][1]
    assert shown["09-agent-app"][1:3] == ["(cd modules/09-agent-app/web && npm ci)",
                                         "(cd modules/09-agent-app/web && npm run build)"]
    for steps in shown.values():
        assert not any("destroy" in s for s in steps)
        assert steps[0].startswith("uv run scripts/params.py to-tfvars params/x.yaml --module")
def test_module_04_builds_the_investigator_and_loads_documents_when_the_investigation_is_on():
    params = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert params["investigation"]["enabled"] is True                       # on by default in the example
    shown = [s.show() for s in try_tool.commands("04-multi-agent", Path("params/x.yaml"), params)]
    build = [i for i, s in enumerate(shown) if "src/build_agent.py --investigator" in s]
    apply = [i for i, s in enumerate(shown) if s.endswith(" apply")]
    assert build and apply and build[0] < apply[0]
    assert shown[-1] == "uv run scripts/load_documents.py params/x.yaml"
    params["investigation"]["enabled"] = False
    off = [s.show() for s in try_tool.commands("04-multi-agent", Path("params/x.yaml"), params)]
    assert not any("--investigator" in s or "load_documents" in s for s in off)
@pytest.mark.parametrize("pack", ["careconnect-health", "careconnect-labs"])
def test_written_inputs_hold_the_pack_values_and_are_not_printed(tmp_path, pack):
    pack_dir = REPO_ROOT / "journey" / pack
    organization = yaml.safe_load((pack_dir / "organization.yaml").read_text(encoding="utf-8"))
    answers = organization["persona"]["demo_verification"]
    modules_dir = tmp_path / "modules"
    verify = json.loads(try_tool.write_inputs("08-ehr-data", pack_dir, modules_dir).read_text(encoding="utf-8"))
    assert verify == {k: answers[k] for k in verify} and {"family_name", "birth_date"} <= set(verify)
    script_path = try_tool.write_inputs("03-agentic-self-service", pack_dir, modules_dir)
    assert script_path == modules_dir / "03-agentic-self-service" / ".build" / "try-script.json"
    script = json.loads(script_path.read_text(encoding="utf-8"))
    assert script[1:-1] == list(verify.values()) and script[0] == script[-1]
    assert try_tool.write_inputs("07-agent-assist", pack_dir, modules_dir) is None
def test_run_prints_only_the_input_path(tmp_path, monkeypatch, capsys):
    written = {}
    def fake_write(module, pack_dir, modules_dir=None):
        path = tmp_path / "try-verify.json"
        path.write_text(json.dumps(try_tool.input_content(module, pack_dir)), encoding="utf-8")
        written["values"] = list(try_tool.input_content(module, pack_dir).values())
        return path
    monkeypatch.setattr(try_tool, "write_inputs", fake_write)
    code = try_tool.run(args("08-ehr-data", write_params(tmp_path)), session=FakeSession(deployed={"08-ehr-data"}),
                        runner=Recorder(), ask=lambda _: "y", env=GENESYS_ENV, manifests=MANIFESTS)
    printed = capsys.readouterr().out
    assert code == 0
    assert "try-verify.json" in printed and "--verify-file .build/try-verify.json" in printed
    for value in written["values"]:
        assert value not in printed
def test_journey_only_module_has_no_driver(tmp_path):
    lines = []
    try_tool.run(args("10-proactive-engagement", write_params(tmp_path), plan=True), session=NoCredentials(),
                 out=lines.append, env={}, manifests=MANIFESTS)
    assert any("journey-only" in line for line in lines)
