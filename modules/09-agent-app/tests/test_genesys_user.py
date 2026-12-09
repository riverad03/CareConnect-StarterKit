"""The access check against Genesys Cloud, with the agent's own token (requirement 2.2). No network."""

from __future__ import annotations

import pytest

from agent_app.genesys_user import NotAllowed, agent_on_conversation

CONV = "0b7a3c6e-2f4d-4a8b-9c1e-5d6f7a8b9c0d"


def fake(me_status=200, conv_status=200, agent="u1"):
    def get(url, token):
        assert token == "tok" and url.startswith("https://api.example.test/")
        if url.endswith("/users/me"):
            return me_status, {"id": "u1"} if me_status == 200 else None
        return conv_status, {"participants": [{"purpose": "customer"}, {"purpose": "agent", "userId": agent}]} if conv_status == 200 else None
    return get


def test_agent_participant_is_allowed():
    assert agent_on_conversation("example.test", "tok", CONV, fake()) == "u1"


@pytest.mark.parametrize("kwargs, code", [
    ({"me_status": 401}, "unauthorized"),
    ({"conv_status": 401}, "unauthorized"),
    ({"conv_status": 403}, "forbidden"),
    ({"conv_status": 404}, "forbidden"),
    ({"agent": "someone-else"}, "forbidden"),
])
def test_everyone_else_is_refused(kwargs, code):
    with pytest.raises(NotAllowed) as exc:
        agent_on_conversation("example.test", "tok", CONV, fake(**kwargs))
    assert exc.value.code == code
