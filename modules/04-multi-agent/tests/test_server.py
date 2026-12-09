"""The A2A server over HTTP: JSON-RPC message/send with one DataPart, and the agent card.

Uses bedrock-agentcore's build_a2a_app (the same app serve_a2a runs) with
Starlette's test client, so no port is opened.
"""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from agent import core
from agent.server import PriorAuthorizationExecutor, agent_card
from conftest import CONFIG

REQUEST = {"procedure_id": "scan", "plan_id": "plan_a", "facts": []}


@pytest.fixture
def client(runtime):
    from bedrock_agentcore.runtime import build_a2a_app

    executor = PriorAuthorizationExecutor(handle=lambda payload: core.handle(payload, lambda: runtime))
    return TestClient(build_a2a_app(executor, agent_card(CONFIG)))


def send(client, parts):
    body = {"jsonrpc": "2.0", "id": "req-1", "method": "message/send",
            "params": {"message": {"role": "user", "messageId": "11111111-1111-4111-8111-111111111111", "parts": parts}}}
    response = client.post("/", json=body)
    assert response.status_code == 200
    return response.json()


def reply_data(rpc: dict) -> dict:
    result = rpc["result"]
    assert result["kind"] == "message" and result["role"] == "agent"
    [part] = result["parts"]
    assert part["kind"] == "data"
    return part["data"]


def test_message_send_returns_the_result(client):
    data = reply_data(send(client, [{"kind": "data", "data": REQUEST}]))
    assert data["determination"] == "not_required" and data["reason_code"] == "covered"
    assert data["ai_generated"] is True


@pytest.mark.parametrize("parts", [
    [{"kind": "text", "text": "Does a scan need approval?"}],
    [{"kind": "data", "data": REQUEST}, {"kind": "data", "data": REQUEST}],
    [{"kind": "data", "data": {**REQUEST, "patient_ref": "pr_EXAMPLE-patient-ref-000000000000"}}],
])
def test_anything_else_is_invalid_input(client, model, parts):
    assert reply_data(send(client, parts)) == {"error": "invalid_input"}
    assert model.calls == []


def test_agent_card(client):
    card = client.get("/.well-known/agent-card.json").json()
    assert card["name"] == "Test PA agent"
    assert [s["id"] for s in card["skills"]] == ["prior_authorization_check"]
    assert card["defaultInputModes"] == ["application/json"]
    assert card["capabilities"]["streaming"] is False


def test_ping(client):
    assert client.get("/ping").status_code == 200
