"""request_handoff: key check, scenario categories only, red flags to the nurses, summary never logged (requirements 3, 5)."""

from __future__ import annotations

import json

import pytest

from conftest import CONV, KEY, request
from careconnect_lib.contracts import InvalidInput
from handoff import handler


def http(body, key=KEY):
    return {"requestContext": {}, "headers": {"X-CareConnect-Key": key} if key else {}, "body": json.dumps(body)}


def call(event, rt):
    return handler.handle_http(event, rt_factory=lambda: rt, expected_key=lambda: KEY)


def test_red_flag_goes_to_the_nurses(rt, genesys):
    assert handler.handoff(request("red_flag", "Reports chest pain."), rt) == {"status": "ok", "route": "queue_urgent"}
    (conv, attrs), = genesys.writes
    assert conv == CONV and attrs["careconnect.handoff_route"] == "queue_urgent" and attrs["careconnect.handoff_category"] == "red_flag"


def test_other_categories_use_the_default_route(rt):
    assert handler.handoff(request("help_a"), rt)["route"] == "queue_general"


def test_unknown_category_is_refused(rt, genesys):
    with pytest.raises(InvalidInput):
        handler.handoff(request("make_it_up"), rt)
    assert genesys.writes == []


def test_extra_fields_and_bad_ids_are_refused(rt):
    with pytest.raises(InvalidInput):
        handler.handoff(request(patient_name="x"), rt)
    with pytest.raises(InvalidInput):
        handler.handoff({**request(), "patient_ref": "someone"}, rt)


def test_http_requires_the_shared_key(rt, genesys):
    assert call(http(request(), key=None), rt)["statusCode"] == 401
    assert call(http(request(), key="wrong-value-for-the-header"), rt)["statusCode"] == 401
    assert genesys.writes == []
    ok = call(http(request()), rt)
    assert ok["statusCode"] == 200 and json.loads(ok["body"])["route"] == "queue_general"


def test_bad_input_is_400_without_echoing_values(rt):
    r = call(http(request("make_it_up")), rt)
    assert r["statusCode"] == 400 and "make_it_up" not in r["body"]


def test_summary_is_never_logged(rt, capsys):
    call(http(request(summary="Patient says their ankles are swollen.")), rt)
    out = capsys.readouterr().out
    assert "ankles" not in out and '"outcome":"ok"' in out


def test_participant_writer_targets_the_customer():
    class Client:
        def __init__(self):
            self.calls = []

        def get(self, path, operation):
            return {"participants": [{"id": "agent-1", "purpose": "agent"}, {"id": "cust-1", "purpose": "customer"}]}

        def request(self, method, path, body, operation):
            self.calls.append((method, path, body))

    client = Client()
    handler.participant_writer(client)(CONV, {"careconnect.handoff_route": "queue_general"})
    method, path, body = client.calls[0]
    assert method == "PATCH" and path.endswith("/participants/cust-1/attributes")
    assert body == {"attributes": {"careconnect.handoff_route": "queue_general"}}
