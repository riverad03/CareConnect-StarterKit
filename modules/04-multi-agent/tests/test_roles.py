"""The Genesys role lookup (spec 04-evidence-investigation, task 4.2; T08). Scripted transport: nothing here has touched
a real Genesys Cloud org, so the real calls are untested. Self-contained (E2).
"""
from __future__ import annotations
import json
import pytest
from investigation.roles import AuthError, GenesysRoleLookup, Identity
USER = "11111111-2222-4333-8444-555555555555"
TOKEN = "abcDEF123456.tokenvalue-SECRET~xyz"  # careconnect:allow-hardcoded: a made-up string the tests use to check a token never leaks; it is not a credential  # pragma: allowlist secret
ROLE = "CareConnect PA Reviewer (demo)"
def me(user=USER, roles=(ROLE,)):
    return json.dumps({"id": user, "name": "A Reviewer", "authorization": {"roles": [{"id": "r1", "name": n} for n in roles]}}).encode()
class Transport:
    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []
    def __call__(self, request):
        self.requests.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return reply
class Clock:
    def __init__(self):
        self.now = 0.0
    def __call__(self):
        return self.now
def lookup(*replies, ttl=30, clock=None, client=None, region="us-east-1"):
    transport = Transport(*replies)
    return GenesysRoleLookup(region, transport=transport, ttl_seconds=ttl, clock=clock or Clock(), client=client), transport
OK = (200, {}, me())
# ------------------------------------------------------------------ resolving a token
def test_a_good_token_gives_the_user_and_their_roles():
    roles, transport = lookup(OK)
    assert roles.resolve(TOKEN) == Identity(USER, frozenset({ROLE}))
    (request,) = transport.requests
    assert request.full_url == "https://api.mypurecloud.com/api/v2/users/me?expand=authorization" and request.get_method() == "GET"
    assert request.get_header("Authorization") == f"Bearer {TOKEN}" and TOKEN not in request.full_url
def test_the_region_picks_the_host():
    roles, transport = lookup(OK, region="eu-west-1")
    roles.resolve(TOKEN)
    assert transport.requests[0].full_url.startswith("https://api.mypurecloud.ie/")
def test_an_unknown_region_is_refused_at_start():
    with pytest.raises(ValueError):
        GenesysRoleLookup("mars-1")
def test_several_roles_come_back():
    roles, _ = lookup((200, {}, me(roles=("A", "B", ROLE))))
    assert roles.resolve(TOKEN).roles == frozenset({"A", "B", ROLE})
# ------------------------------------------------------------------ everything that isn't a clean answer is "not authenticated"
@pytest.mark.parametrize("reply", [(401, {}, b""), (403, {}, b""), (404, {}, b""), (429, {}, b""), (500, {}, b""), (0, {}, b""),
                                   (200, {}, b""), (200, {}, b"not json"), (200, {}, b"[]"), (200, {}, b"{}"),
                                   (200, {}, json.dumps({"id": USER}).encode()),
                                   (200, {}, json.dumps({"id": USER, "authorization": {}}).encode()),
                                   (200, {}, json.dumps({"id": USER, "authorization": {"roles": [{"id": "x"}]}}).encode()),
                                   (200, {}, json.dumps({"id": USER, "authorization": {"roles": "admin"}}).encode()),
                                   (200, {}, json.dumps({"id": "not-a-uuid", "authorization": {"roles": []}}).encode()),
                                   (200, {}, json.dumps({"id": 7, "authorization": {"roles": []}}).encode()),
                                   (200, {}, json.dumps({"id": USER, "authorization": {"roles": [{"name": 7}]}}).encode())])
def test_anything_but_a_clean_answer_is_not_authenticated(reply):
    roles, _ = lookup(reply)
    with pytest.raises(AuthError):
        roles.resolve(TOKEN)
@pytest.mark.parametrize("status", [201, 204, 301, 401, 403, 404, 429, 500, 502, 0])
def test_a_good_looking_body_under_the_wrong_status_is_not_authenticated(status):
    """An error page, a proxy or a redirect can carry JSON that looks like a user. Only a 200 counts."""
    roles, _ = lookup((status, {}, me()))
    with pytest.raises(AuthError):
        roles.resolve(TOKEN)
def test_a_user_with_no_roles_is_authenticated_but_holds_none():
    roles, _ = lookup((200, {}, me(roles=())))
    assert roles.resolve(TOKEN).roles == frozenset()
@pytest.mark.parametrize("token", ["", "short", "a" * 4097, "has space in it 12345", "line\nbreak12345", None, 7, b"bytes12345", "quote\"12345"])
def test_a_token_that_cant_be_one_is_refused_without_a_request(token):
    roles, transport = lookup(OK)
    with pytest.raises(AuthError):
        roles.resolve(token)
    assert transport.requests == []
def test_the_token_is_never_in_an_error():
    roles, _ = lookup((401, {}, b""))
    with pytest.raises(AuthError) as error:
        roles.resolve(TOKEN)
    assert TOKEN not in str(error.value) and TOKEN not in repr(error.value) and "SECRET" not in repr(error.value.args)
# ------------------------------------------------------------------ the short cache
def test_a_burst_of_calls_is_one_request_and_a_revoked_role_counts_within_the_window():
    clock = Clock()
    roles, transport = lookup((200, {}, me()), (200, {}, me(roles=())), clock=clock)
    assert roles.resolve(TOKEN).roles == frozenset({ROLE})
    clock.now = 29
    assert roles.resolve(TOKEN).roles == frozenset({ROLE}) and len(transport.requests) == 1
    clock.now = 30
    assert roles.resolve(TOKEN).roles == frozenset() and len(transport.requests) == 2          # after the window: asked again, role gone
def test_each_token_has_its_own_entry():
    other = "zzzZZZ999999.othertoken-value~abc"
    roles, transport = lookup((200, {}, me()), (200, {}, me(user="99999999-2222-4333-8444-555555555555", roles=())))
    assert roles.resolve(TOKEN).user_id == USER
    assert roles.resolve(other).user_id.startswith("9999") and len(transport.requests) == 2
    assert roles.resolve(TOKEN).user_id == USER and len(transport.requests) == 2
def test_a_failure_is_not_cached_and_clears_the_entry():
    clock = Clock()
    roles, transport = lookup(OK, (401, {}, b""), OK, clock=clock, ttl=10)
    roles.resolve(TOKEN)
    clock.now = 11
    with pytest.raises(AuthError):
        roles.resolve(TOKEN)
    assert roles.resolve(TOKEN).user_id == USER and len(transport.requests) == 3
def test_the_cache_keys_are_hashes_not_tokens():
    roles, _ = lookup(OK)
    roles.resolve(TOKEN)
    assert all(len(k) == 64 and TOKEN not in k for k in roles._cache)
def test_the_cache_does_not_grow_without_bound():
    clock = Clock()
    roles, _ = lookup(OK, ttl=5, clock=clock)
    for n in range(50):
        clock.now = n * 10                                  # each call is past the window of the one before
        roles.resolve(f"token{n:04d}-padding-padding")
    assert len(roles._cache) == 1
# ------------------------------------------------------------------ roles by user ID (the recheck)
class FakeClient:
    def __init__(self, data=None, error=None):
        self.data, self.error, self.paths = data, error, []
    def get(self, path, operation="get"):
        self.paths.append(path)
        if self.error:
            raise self.error
        return self.data
def test_roles_of_asks_for_that_user_with_the_service_credential():
    client = FakeClient({"id": USER, "authorization": {"roles": [{"name": ROLE}, {"name": "Other"}]}})
    roles, transport = lookup(OK, client=client)
    assert roles.roles_of(USER) == frozenset({ROLE, "Other"})
    assert client.paths == [f"/api/v2/users/{USER}?expand=authorization"] and transport.requests == []
@pytest.mark.parametrize("client", [None, FakeClient(error=RuntimeError("down")), FakeClient({}), FakeClient({"authorization": {"roles": [{"id": "x"}]}}),
                                    FakeClient("nope")])
def test_roles_of_that_cant_be_established_is_none(client):
    roles, _ = lookup(OK, client=client)
    assert roles.roles_of(USER) is None
@pytest.mark.parametrize("user_id", ["", "not-a-uuid", "../users", USER + "/x", None, 7])
def test_roles_of_refuses_anything_that_is_not_a_user_id_without_a_request(user_id):
    client = FakeClient({"authorization": {"roles": []}})
    roles, _ = lookup(OK, client=client)
    assert roles.roles_of(user_id) is None and client.paths == []
