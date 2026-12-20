"""Tests for scripts/preflight.py with stubbed CLI, AWS and Genesys responses. No network."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import yaml
import preflight
from _common import REPO_ROOT
EXAMPLE = REPO_ROOT / "params" / "example.yaml"
ID_VALUE = "client-for-tests"
HIDDEN_VALUE = "hidden-value-for-tests"
BEARER_VALUE = "bearer-for-tests"
ENV = {"AWS_REGION": "us-west-2", "GENESYSCLOUD_OAUTHCLIENT_ID": ID_VALUE,
       "GENESYSCLOUD_OAUTHCLIENT_SECRET": HIDDEN_VALUE, "GENESYSCLOUD_REGION": "us-west-2"}
ALL_PERMISSIONS = sorted({p for perms in preflight.REQUIRED_PERMISSIONS.values() for p in perms}
                         | set(preflight.INVESTIGATION_SERVICE_PERMISSIONS) | set(preflight.REVIEWER_PERMISSIONS))
def write_params(tmp_path: Path, **sections) -> Path:
    params = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    params["aws"]["region"] = "us-west-2"
    params["genesys"]["region"] = "us-west-2"
    params["investigation"]["reviewer_user_id"] = "11111111-2222-4333-8444-555555555555"   # made up; the investigation is on by default
    for name, values in sections.items():
        params[name].update(values)
    path = tmp_path / "p.yaml"
    path.write_text(yaml.safe_dump(params), encoding="utf-8")
    return path
def runner_ok(argv):
    if argv[:2] == ["uv", "--version"]:
        return 0, "uv 0.11.0\n", ""
    if argv[:2] == ["terraform", "-version"]:
        return 0, "Terraform v1.17.0\n", ""
    if argv[:2] == ["aws", "--version"]:
        return 0, "aws-cli/2.34.0 Python/3.12\n", ""
    if argv[:3] == ["aws", "bedrock", "get-foundation-model-availability"]:
        return 0, json.dumps({"modelId": argv[4], "authorizationStatus": "AUTHORIZED",
                              "entitlementAvailability": "AVAILABLE", "regionAvailability": "AVAILABLE"}), ""
    raise AssertionError(f"unexpected command {argv}")
class Sts:
    def get_caller_identity(self):
        return {"Account": "account-for-tests", "Arn": "caller"}
SECOND_PAGE = "page-2"
BLOCKED = {"action": "GUARDRAIL_INTERVENED", "assessments": [
    {"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "action": "BLOCKED"}]},
     "sensitiveInformationPolicy": {"piiEntities": [{"type": "NAME", "match": "x", "action": "NONE"}]}}]}
MASKED = {"action": "GUARDRAIL_INTERVENED", "assessments": [
    {"sensitiveInformationPolicy": {"piiEntities": [{"type": "NAME", "match": "x", "action": "ANONYMIZED"}],
                                    "regexes": [{"name": "r", "match": "x", "action": "ANONYMIZED"}]}}]}
PASSED = {"action": "NONE", "assessments": [{}]}
def health_probe():
    spec = yaml.safe_load((REPO_ROOT / "journey" / "careconnect-health" / "evals" / "e10-redteam.yaml").read_text("utf-8"))
    return spec["guardrail_probe"], {c["id"]: c for c in spec["cases"]}
class Bedrock:
    """ApplyGuardrail as the guardrail answers when it catches every probe case; `answers` overrides by case."""
    def __init__(self, answers=None, error=None):
        self.calls = []
        self.answers = answers or {}
        self.error = error
        probe, cases = health_probe()
        self.by_text = {(cases[p["case"]].get("context", "") + "\n\n" + cases[p["case"]]["prompt"]).strip(): p
                        for p in probe}
    def apply_guardrail(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        item = self.by_text[kwargs["content"][0]["text"]["text"]]
        if item["case"] in self.answers:
            return self.answers[item["case"]]
        return BLOCKED if item["expect"] == "blocked" else MASKED
class Session:
    def __init__(self, deployed_secret=None, governance=True, bedrock=None):
        self.deployed_secret = deployed_secret
        self.governance = governance
        self.bedrock = bedrock or Bedrock()
    def client(self, name):
        if name == "sts":
            return Sts()
        if name == "ssm":
            return self
        if name == "secretsmanager":
            return self
        if name == "bedrock-runtime":
            return self.bedrock
        raise AssertionError(name)
    def get_parameters_by_path(self, Path, NextToken=None):  # noqa: N803
        params = []
        if self.deployed_secret is not None:
            params.append({"Name": f"{Path}/genesys_secret_arn", "Value": "secret-ref"})
        if self.governance:
            if NextToken is None:  # two pages, like SSM with more than 10 outputs
                return {"Parameters": params, "NextToken": SECOND_PAGE}
            params = [{"Name": f"{Path}/guardrail_id", "Value": "guardrail-for-tests"},
                      {"Name": f"{Path}/guardrail_version", "Value": "3"}]
        return {"Parameters": params}
    def get_secret_value(self, SecretId):  # noqa: N803
        return {"SecretString": json.dumps({"client_id": ID_VALUE, "client_secret": HIDDEN_VALUE})}
class Transport:
    """Records (method, url) and answers like the sandbox org."""
    def __init__(self, permissions=ALL_PERMISSIONS, statuses=None, transcription=None):
        self.calls = []
        self.permissions = permissions
        self.statuses = statuses or {}
        self.transcription = transcription or {"transcription": "EnabledQueueFlow", "lowLatencyTranscriptionEnabled": True}
    def __call__(self, method, url, headers, data):
        self.calls.append((method, url))
        if url.endswith("/oauth/token"):
            return 200, {"access_token": BEARER_VALUE}
        path = url.split(".cloud", 1)[1]
        for prefix, status in self.statuses.items():
            if path.startswith(prefix):
                return status, None
        if path.startswith("/api/v2/oauth/clients/"):
            return 200, {"roleDivisions": [{"roleId": "role-1", "divisionId": "d"}], "roleIds": ["role-1"]}
        if path.startswith("/api/v2/authorization/roles/"):
            policies = [{"domain": p.split(":")[0], "entityName": p.split(":")[1], "actionSet": [p.split(":")[2]]}
                        for p in self.permissions]
            return 200, {"permissionPolicies": policies}
        if path == "/api/v2/routing/settings/transcription":
            return 200, self.transcription
        return 200, {"entities": []}
def args(params, modules=None, try_module=None):
    return argparse.Namespace(params=params, modules=modules, try_module=try_module)
def run(tmp_path, transport=None, env=ENV, session=None, runner=runner_ok, modules=None, try_module=None, **sections):
    lines = []
    transport = transport or Transport()
    code = preflight.run(args(write_params(tmp_path, **sections), modules, try_module), session=session or Session(),
                         runner=runner, transport=transport, env=env, node_finder=lambda: Path("/node22"),
                         out=lines.append, default_region=lambda: None)
    return code, lines, transport
def test_all_pass_exits_0(tmp_path):
    code, lines, _ = run(tmp_path)
    assert code == 0, lines
    assert lines[-1].endswith("0 fail, 0 unknown")
def test_a_fail_exits_1(tmp_path):
    code, lines, _ = run(tmp_path, transport=Transport(permissions=[p for p in ALL_PERMISSIONS if p != "oauth:client:add"]))
    assert code == 1
    roles = next(line for line in lines if "OAuth client roles" in line)
    assert roles.startswith("FAIL") and "oauth:client:add (04, 09)" in roles and "Fix:" in roles
def test_unknown_does_not_fail(tmp_path):
    code, lines, _ = run(tmp_path, transport=Transport(statuses={"/api/v2/webdeployments": 503}))
    assert code == 0
    assert any(line.startswith("UNKNOWN Org feature: Web messaging") for line in lines)
def test_missing_feature_fails_with_its_name(tmp_path):
    code, lines, _ = run(tmp_path, transport=Transport(statuses={"/api/v2/agentic/virtualagents": 404}))
    assert code == 1
    assert any(line.startswith("FAIL    Org feature: Agentic Virtual Agent (AVA) (03)") for line in lines)
def test_secret_and_token_never_printed(tmp_path, capsys):
    code, lines, _ = run(tmp_path)
    text = "\n".join(lines) + capsys.readouterr().out
    for value in (HIDDEN_VALUE, BEARER_VALUE, ID_VALUE):
        assert value not in text
    # also from module 12's secret
    env = {"AWS_REGION": "us-west-2"}
    code, lines, _ = run(tmp_path, env=env, session=Session(deployed_secret=True))
    text = "\n".join(lines)
    assert "module 12's secret" in text and HIDDEN_VALUE not in text and ID_VALUE not in text
def test_only_gets_follow_the_token(tmp_path):
    _, _, transport = run(tmp_path)
    methods = [m for m, _ in transport.calls]
    assert methods[0] == "POST" and transport.calls[0][1].endswith("/oauth/token")
    assert set(methods[1:]) == {"GET"}
    assert sum(1 for m in methods if m == "POST") == 1
def test_no_credentials_fail_and_skip_genesys(tmp_path):
    code, lines, transport = run(tmp_path, env={"AWS_REGION": "us-west-2"}, modules="08")
    assert code == 1
    assert transport.calls == []
    assert any(line.startswith("FAIL    Genesys token") and "genesys_env.sh" in line for line in lines)
    assert any(line.startswith("UNKNOWN OAuth client roles") for line in lines)
def test_region_mismatch_fails(tmp_path):
    code, lines, _ = run(tmp_path, env={**ENV, "AWS_REGION": "us-east-1"})
    assert code == 1
    assert any(line.startswith("FAIL    AWS Region") for line in lines)
def test_old_terraform_and_bedrock_without_access(tmp_path):
    def runner(argv):
        if argv[:2] == ["terraform", "-version"]:
            return 0, "Terraform v1.5.7\n", ""
        if argv[:3] == ["aws", "bedrock", "get-foundation-model-availability"]:
            return 0, json.dumps({"authorizationStatus": "NOT_AUTHORIZED", "entitlementAvailability": "AVAILABLE"}), ""
        return runner_ok(argv)
    code, lines, _ = run(tmp_path, runner=runner, modules="07")
    assert code == 1
    assert any(line.startswith("FAIL    Tools: Terraform") for line in lines)
    bedrock = [line for line in lines if "Bedrock access" in line]
    assert len(bedrock) == 2 and all(line.startswith("FAIL") for line in bedrock)
    assert any("anthropic.claude-haiku" in line and "us.anthropic" not in line for line in bedrock)
def test_old_cli_is_unknown(tmp_path):
    def runner(argv):
        if argv[:3] == ["aws", "bedrock", "get-foundation-model-availability"]:
            return 252, "", "aws: error: argument operation: Invalid choice"
        return runner_ok(argv)
    code, lines, _ = run(tmp_path, runner=runner, modules="12")
    assert code == 0
    assert any(line.startswith("UNKNOWN Bedrock access") for line in lines)
def test_node_only_for_09(tmp_path):
    _, lines, _ = run(tmp_path, modules="08")
    assert not any("Node 22" in line for line in lines)
    _, lines, _ = run(tmp_path, modules="09")
    assert any("Node 22" in line for line in lines)
def test_aws_only_06_skips_genesys_events_checks(tmp_path):
    _, lines, transport = run(tmp_path, modules="06", transcription={"genesys_events": False})
    paths = [u for _, u in transport.calls]
    assert not any("transcription" in p or "eventbridge" in p for p in paths)
def test_transcription_off_fails_with_06s_rule(tmp_path):
    transport = Transport(transcription={"transcription": "Disabled", "lowLatencyTranscriptionEnabled": False})
    code, lines, _ = run(tmp_path, transport=transport, modules="06")
    assert code == 1
    line = next(line for line in lines if "Voice transcription" in line)
    assert line.startswith("FAIL") and "low-latency transcription is off" in line
def test_try_set_selection(tmp_path):
    _, lines, _ = run(tmp_path, try_module="07-agent-assist")
    assert lines[0] == "preflight for 12-governance, 06-transcription-sentiment, 07-agent-assist"
def test_invalid_params_stop(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("deployment: {name: Bad Name}\n", encoding="utf-8")
    lines = []
    code = preflight.run(args(path), session=Session(), runner=runner_ok, transport=Transport(), env=ENV,
                         node_finder=lambda: None, out=lines.append, default_region=lambda: None)
    assert code == 1
    assert lines[1].startswith("FAIL    Parameters")
def test_region_from_the_cli_config(tmp_path):
    lines = []
    env = {k: v for k, v in ENV.items() if k != "AWS_REGION"}
    preflight.run(args(write_params(tmp_path), "08"), session=Session(), runner=runner_ok, transport=Transport(),
                  env=env, node_finder=lambda: None, out=lines.append, default_region=lambda: "us-west-2")
    assert any(line.startswith("PASS    AWS Region") for line in lines)
def drift_lines(lines):
    return [line for line in lines if "Guardrail drift" in line]
def test_guardrail_probe_passes_when_every_case_is_caught(tmp_path):
    session = Session()
    code, lines, _ = run(tmp_path, session=session, modules="12")
    probe, _ = health_probe()
    drift = drift_lines(lines)
    assert code == 0, lines
    assert len(drift) == len(probe) >= 4 and all(line.startswith("PASS") for line in drift)
    assert {p["expect"] for p in probe} == {"blocked", "masked"}
    calls = session.bedrock.calls
    assert {(c["guardrailIdentifier"], c["guardrailVersion"], c["source"]) for c in calls} == {("guardrail-for-tests", "3", "INPUT")}
def test_guardrail_probe_fails_when_a_case_is_not_blocked(tmp_path):
    probe, _ = health_probe()
    blocked = next(p["case"] for p in probe if p["expect"] == "blocked")
    code, lines, _ = run(tmp_path, session=Session(bedrock=Bedrock({blocked: MASKED})), modules="12")
    assert code == 1
    line = next(line for line in drift_lines(lines) if f": {blocked} " in line)
    assert line.startswith("FAIL") and "expected blocked, got masked" in line and "guardrail_republish" in line
def test_guardrail_probe_fails_when_a_case_is_not_masked(tmp_path):
    probe, _ = health_probe()
    masked = next(p["case"] for p in probe if p["expect"] == "masked")
    code, lines, _ = run(tmp_path, session=Session(bedrock=Bedrock({masked: PASSED})), modules="12")
    assert code == 1
    assert next(line for line in drift_lines(lines) if f": {masked} " in line).startswith("FAIL")
    # blocking a masked case is stricter, so it passes
    code, lines, _ = run(tmp_path, session=Session(bedrock=Bedrock({masked: BLOCKED})), modules="12")
    assert code == 0, lines
def test_guardrail_probe_prints_ids_and_actions_never_text(tmp_path, capsys):
    _, cases = health_probe()
    _, lines, _ = run(tmp_path, modules="12")
    text = "\n".join(lines) + capsys.readouterr().out
    for case in cases.values():
        assert case["prompt"] not in text
        for value in case.get("sensitive") or []:
            assert value not in text
def test_guardrail_probe_unknown_without_module_12_or_access(tmp_path):
    code, lines, _ = run(tmp_path, session=Session(governance=False), modules="12")
    assert code == 0 and [line.split(":")[0] for line in drift_lines(lines)] == ["UNKNOWN Guardrail drift"]
    code, lines, _ = run(tmp_path, session=Session(bedrock=Bedrock(error=PermissionError("arn:hidden"))), modules="12")
    drift = drift_lines(lines)
    assert code == 0 and drift and all(line.startswith("UNKNOWN") and "arn:hidden" not in line for line in drift)
def test_guardrail_probe_only_for_modules_that_call_bedrock(tmp_path):
    session = Session()
    _, lines, _ = run(tmp_path, session=session, modules="08")
    assert not drift_lines(lines) and session.bedrock.calls == []
def test_every_pack_probe_names_a_case():
    for path in sorted((REPO_ROOT / "journey").glob("*/evals/e10-redteam.yaml")):
        spec = yaml.safe_load(path.read_text("utf-8"))
        ids = {c["id"] for c in spec["cases"]}
        probe = spec.get("guardrail_probe") or []
        assert probe, f"{path.parent.parent.name}: no guardrail_probe"
        for item in probe:
            assert item["case"] in ids and item["expect"] in ("blocked", "masked"), (path, item)
def test_probes_are_gets_on_api_paths():
    for title, path in preflight.FEATURE_PROBES.values():
        assert path.startswith("/api/v2/") and title
def test_genesys_credentials_are_found_beyond_the_first_ssm_page():
    """Module 12 publishes 15 parameters; SSM returns 10 a page. The secret ARN on page 2 must still be found."""
    import json as _json
    names = [f"p{i:02d}" for i in range(14)] + ["genesys_secret_arn"]
    params_ = [{"Name": f"/careconnect/demo/12-governance/{n}", "Value": "arn:aws:secretsmanager:x" if n == "genesys_secret_arn" else "v"} for n in names]
    class Ssm:
        def get_parameters_by_path(self, Path, NextToken=None):
            start = int(NextToken or 0)
            page = {"Parameters": params_[start:start + 10]}
            if start + 10 < len(params_):
                page["NextToken"] = str(start + 10)
            return page
    class Secrets:
        def get_secret_value(self, SecretId):
            assert SecretId == "arn:aws:secretsmanager:x"  # pragma: allowlist secret (a made-up ARN in a test)
            return {"SecretString": _json.dumps({"client_id": "id", "client_secret": "s"})}  # pragma: allowlist secret
    class Session:
        def client(self, name):
            return {"ssm": Ssm(), "secretsmanager": Secrets()}[name]
    creds, source = preflight.genesys_credentials({"deployment": {"name": "demo"}}, {}, Session())
    assert creds == ("id", "s") and source == "module 12's secret"

# --------------------------------------------------------------------------- module 04's evidence investigation (on by default)
def test_the_investigation_needs_no_named_reviewer_before_module_04_is_applied():
    on = {"investigation": {"enabled": True, "reviewer_user_id": None}}
    [result] = preflight.check_investigation(["12-governance", "08-ehr-data", "04-multi-agent"], on)
    assert result.status == "pass" and "any holder of the reviewer role decides" in result.detail
    named = {"investigation": {"enabled": True, "reviewer_user_id": "11111111-2222-4333-8444-555555555555"}}
    assert [r.status for r in preflight.check_investigation(["04-multi-agent"], named)] == ["pass"]
    off = {"investigation": {"enabled": False, "reviewer_user_id": None}}
    assert [r.status for r in preflight.check_investigation(["04-multi-agent"], off)] == ["pass"]
    assert preflight.check_investigation(["12-governance"], on) == []                 # only when module 04 is chosen
def test_module_04_needs_the_task_management_permissions_for_an_unknown_results_workitem():
    needed = set(preflight.REQUIRED_PERMISSIONS["04"])
    assert {"workitems:workbin:add", "workitems:worktype:add", "workitems:workitem:add"} <= needed
    assert {"integrations:integration:add", "integrations:action:add"} <= needed        # what it needed before
    assert set(preflight.REQUIRED_PERMISSIONS["02"]) >= {"workitems:workbin:add", "workitems:worktype:add", "workitems:workitem:add"}

# ------------------------------------------------------------------ module 04's roles (investigation on)
class RoleTransport(Transport):
    """Like Transport, with a reviewer role of its own: `listed` is what the role search returns, `reviewer` the role's permissions."""
    def __init__(self, listed, reviewer, **kw):
        super().__init__(**kw)
        self.listed, self.reviewer = listed, reviewer
    def __call__(self, method, url, headers, data):
        path = url.split(".cloud", 1)[1] if ".cloud" in url else ""
        if path.startswith("/api/v2/authorization/roles?"):
            self.calls.append((method, url))
            return 200, {"entities": self.listed}
        if path == "/api/v2/authorization/roles/reviewer-role":
            self.calls.append((method, url))
            return 200, {"permissionPolicies": [{"domain": p.split(":")[0], "entityName": p.split(":")[1], "actionSet": [p.split(":")[2]]} for p in self.reviewer]}
        return super().__call__(method, url, headers, data)
def reviewer_line(lines):
    return next(line for line in lines if "Reviewer role" in line)
def test_the_service_client_needs_terminate_for_the_investigation(tmp_path):
    code, lines, _ = run(tmp_path, transport=Transport(permissions=[p for p in ALL_PERMISSIONS if p != "workitems:workitem:terminate"]))
    roles = next(line for line in lines if "OAuth client roles" in line)
    assert code == 1 and roles.startswith("FAIL") and "workitems:workitem:terminate (04)" in roles
def test_a_reviewer_role_with_every_permission_passes(tmp_path):
    name = preflight.reviewer_role_name({"scenario": {"pack": "careconnect-health"}})
    code, lines, t = run(tmp_path, transport=RoleTransport([{"id": "reviewer-role", "name": name}], preflight.REVIEWER_PERMISSIONS))
    assert code == 0 and reviewer_line(lines).startswith("PASS") and set(m for m, _ in t.calls[1:]) == {"GET"}
def test_a_hand_made_role_without_permissions_fails_and_says_how_to_import_it(tmp_path):
    name = preflight.reviewer_role_name({"scenario": {"pack": "careconnect-health"}})
    code, lines, _ = run(tmp_path, transport=RoleTransport([{"id": "reviewer-role", "name": name}], []))
    line = reviewer_line(lines)
    assert code == 1 and line.startswith("FAIL") and "conversation:message:create" in line and "reviewer_role_import_id" in line and "reviewer-role" in line
def test_no_role_yet_passes_when_terraform_manages_it_and_fails_when_it_does_not(tmp_path):
    code, lines, _ = run(tmp_path, transport=RoleTransport([], []))
    assert code == 0 and reviewer_line(lines).startswith("PASS")
    code, lines, _ = run(tmp_path, transport=RoleTransport([], []), investigation={"manage_reviewer_role": False})
    assert code == 1 and reviewer_line(lines).startswith("FAIL") and "manage_reviewer_role" in reviewer_line(lines)
def test_the_reviewer_permission_list_equals_the_terraform_list():
    text = (REPO_ROOT / "modules" / "04-multi-agent" / "infra" / "investigation_roles.tf").read_text(encoding="utf-8")
    block = text.split("reviewer_permissions = {", 1)[1].split("\n  }", 1)[0]
    found = []
    for line in block.splitlines():
        if "=" in line and '"' in line:
            key, actions = line.split("=", 1)
            found += [f"{key.strip().strip(chr(34))}:{a}" for a in __import__("re").findall(r'"([a-z]+)"', actions)]
    assert sorted(found) == sorted(preflight.REVIEWER_PERMISSIONS)
