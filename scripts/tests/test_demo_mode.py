"""Tests for scripts/demo_mode.py with a stubbed reset, SSM and Genesys API. No network."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import yaml
import demo_mode
from _common import REPO_ROOT
EXAMPLE = REPO_ROOT / "params" / "example.yaml"
EMAIL = "demo.agent@example.invalid"
USER_ID = "user-for-tests"
QUEUES = {"nurse_line": "queue-nurse", "patient_services": "queue-services"}
def write_params(tmp_path: Path, email=EMAIL, pack="careconnect-health") -> Path:
    params = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    params["frontdoor"]["agent_email"] = email
    params["scenario"]["pack"] = pack
    path = tmp_path / "d.yaml"
    path.write_text(yaml.safe_dump(params), encoding="utf-8")
    return path
class Paginator:
    def __init__(self, deployed):
        self.deployed = deployed
    def paginate(self, Path):  # noqa: N803
        if self.deployed and Path.endswith("/01-front-door"):
            return [{"Parameters": [{"Name": f"{Path}/queue_ids", "Value": json.dumps(QUEUES)}]}]
        return [{"Parameters": []}]
class Lambda:
    """Records bridge invocations; answers the way the bridge does."""
    def __init__(self, error=None, answer=b'{"status": "warm"}'):
        self.calls, self.error, self.answer = [], error, answer
    def invoke(self, FunctionName, Payload):  # noqa: N803
        if self.error:
            raise self.error
        self.calls.append((FunctionName, json.loads(Payload)))
        import io
        return {"Payload": io.BytesIO(self.answer)}
class NotDeployed(Exception):
    pass
NotDeployed.__name__ = "ResourceNotFoundException"
class Session:
    def __init__(self, deployed=True, bridge=None):
        self.deployed = deployed
        self.bridge = bridge or Lambda()
    def client(self, name):
        assert name in ("ssm", "lambda")
        if name == "lambda":
            return self.bridge
        return self
    def get_paginator(self, name):
        return Paginator(self.deployed)
WAITING = {"participants": [{"purpose": "customer"}, {"purpose": "acd", "queueId": "queue-nurse"}]}
class Api:
    def __init__(self):
        self.calls = []
    def __call__(self, method, path, body=None):
        self.calls.append((method, path))
        if path == "/api/v2/analytics/conversations/details/query":
            return {"conversations": [{"conversationId": "conv-1", "conversationStart": "2026-11-20T10:00:00Z"}]}
        if path == "/api/v2/conversations/conv-1":
            return WAITING
        if path == "/api/v2/users/search":
            assert body["query"][0]["value"] == EMAIL
            return {"results": [{"id": USER_ID, "email": EMAIL}]}
        if path.endswith("/routingstatus"):
            return {"status": "OFF_QUEUE"}
        if path.endswith("/presences/PURECLOUD") and method == "GET":
            return {"presenceDefinition": {"id": "p-away", "systemPresence": "Away"}}
        if path.startswith("/api/v2/presencedefinitions"):
            return {"entities": [{"id": "p-avail-2", "systemPresence": "Available", "primary": False},
                                 {"id": "p-avail", "systemPresence": "Available", "primary": True},
                                 {"id": "p-queue", "systemPresence": "On Queue", "primary": True}]}
        return {}
    def writes(self):
        reads = {"/api/v2/analytics/conversations/details/query", "/api/v2/users/search"}
        return [(m, p) for m, p in self.calls if m != "GET" and p not in reads]
class Reset:
    def __init__(self, code=0):
        self.argv = None
        self.code = code
    def __call__(self, argv):
        self.argv = argv
        return self.code
def args(params, apply=False, expect=None, presence="available"):
    return argparse.Namespace(params=params, apply=apply, expect_records=expect, presence=presence)
def run(tmp_path, reset=None, api=None, session=None, **kw):
    lines = []
    reset = reset or Reset()
    api = api or Api()
    params = kw.pop("params", None) or write_params(tmp_path)
    code = demo_mode.run(args(params, **kw), session=session or Session(), api=api, reset=reset, out=lines.append)
    return code, lines, reset, api
def test_dry_run_changes_nothing(tmp_path):
    code, lines, reset, api = run(tmp_path)
    assert code == 0
    assert "--apply" not in reset.argv
    assert reset.argv == ["--deployment", "demo", "--region", "us-east-1", "--pack", "careconnect-health"]
    assert api.writes() == []
    assert "  would_disconnect conv-1" in lines
    assert any("would set Available" in line for line in lines)
def test_apply_passes_expect_through_and_writes(tmp_path):
    code, lines, reset, api = run(tmp_path, apply=True, expect=30)
    assert code == 0
    assert reset.argv[-3:] == ["--apply", "--expect", "30"]
    assert ("POST", "/api/v2/conversations/conv-1/disconnect") in api.writes()
    assert ("PATCH", f"/api/v2/users/{USER_ID}/presences/PURECLOUD") in api.writes()
def test_reset_refusal_stops_before_genesys(tmp_path):
    code, lines, _, api = run(tmp_path, reset=Reset(code=1), apply=True, expect=29)
    assert code == 1
    assert api.calls == []
    assert any("demo mode stopped" in line for line in lines)
def test_apply_needs_expect(tmp_path):
    code, _, reset, _ = run(tmp_path, apply=True)
    assert code == 2 and reset.argv is None
def test_presence_changes_only_with_apply(tmp_path):
    _, _, _, api = run(tmp_path)
    assert not any(m == "PATCH" for m, _ in api.calls)
    patched = []
    class Recording(Api):
        def __call__(self, method, path, body=None):
            if method == "PATCH":
                patched.append(body)
            return super().__call__(method, path, body)
    run(tmp_path, api=Recording(), apply=True, expect=0, presence="on_queue")
    assert patched == [{"presenceDefinition": {"id": "p-queue"}}]
    patched.clear()
    run(tmp_path, api=Recording(), apply=True, expect=0)
    assert patched == [{"presenceDefinition": {"id": "p-avail"}}]
def test_user_id_printed_never_the_email(tmp_path, capsys):
    _, lines, _, _ = run(tmp_path)
    text = "\n".join(lines) + capsys.readouterr().out
    assert USER_ID in text
    assert EMAIL not in text and "example.invalid" not in text
def test_no_agent_email(tmp_path):
    _, lines, _, api = run(tmp_path, params=write_params(tmp_path, email=None))
    assert any("frontdoor.agent_email isn't set" in line for line in lines)
    assert not any(p == "/api/v2/users/search" for _, p in api.calls)
def test_module_01_not_deployed(tmp_path):
    code, lines, _, api = run(tmp_path, session=Session(deployed=False))
    assert code == 0
    assert any("module 01 isn't deployed" in line for line in lines)
def test_demo_script_line(tmp_path):
    _, lines, _, _ = run(tmp_path)
    script = (REPO_ROOT / "journey" / "careconnect-health" / "demo-script.md").read_text(encoding="utf-8").splitlines()
    heading = next(line for line in script if line.startswith("## Step"))
    first = next(line for line in script[script.index(heading):] if line[:2] == "1.")
    assert f"demo script (journey/careconnect-health/demo-script.md): {heading[3:]}" in lines
    assert f"  {first}" in lines
def test_demo_script_line_for_every_pack():
    for pack in ("careconnect-health", "careconnect-labs"):
        heading, line = demo_mode.first_step(REPO_ROOT / "journey" / pack / "demo-script.md")
        assert heading.startswith("Step 1") and line.startswith("1. ")
def test_the_bridge_is_warmed_only_with_apply_and_only_with_the_warm_up_event(tmp_path):
    session = Session()
    _, lines, _, _ = run(tmp_path, session=session)
    assert session.bridge.calls == []
    assert any("would invoke careconnect-demo-04-pa-bridge once with the warm-up event" in line for line in lines)
    session = Session()
    code, lines, _, _ = run(tmp_path, session=session, apply=True, expect=0)
    assert code == 0 and session.bridge.calls == [("careconnect-demo-04-pa-bridge", {"careconnect_warmup": True})]
    assert any("warmed (one invocation)" in line for line in lines)
def test_a_bridge_that_is_not_deployed_or_fails_never_stops_demo_mode(tmp_path):
    for error, text in ((NotDeployed("x"), "isn't deployed here"), (RuntimeError("secret detail"), "the warm-up failed (RuntimeError)")):
        code, lines, _, _ = run(tmp_path, session=Session(bridge=Lambda(error=error)), apply=True, expect=0)
        assert code == 0 and any(text in line for line in lines)
        assert not any("secret detail" in line for line in lines)
    code, lines, _, _ = run(tmp_path, session=Session(bridge=Lambda(answer=b'{"status": "other"}')), apply=True, expect=0)
    assert code == 0 and any("did not answer the warm-up" in line for line in lines)
def test_a_refused_reset_does_not_warm_the_bridge(tmp_path):
    session = Session()
    run(tmp_path, session=session, reset=Reset(code=1), apply=True, expect=1)
    assert session.bridge.calls == []
