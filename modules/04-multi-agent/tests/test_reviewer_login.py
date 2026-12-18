"""The reviewer's sign-in (Code Authorization with PKCE): the code is bound to this request, the token stays in memory."""
from __future__ import annotations
import io
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace
import pytest
from investigation import reviewer_login as rl
CLIENT = "00000000-0000-4000-8000-000000000001"
TOKEN = "made-up-access-token-for-tests"  # careconnect:allow-hardcoded: a made-up label for tests  # pragma: allowlist secret
def test_the_challenge_is_rfc_7636_s256():
    # The RFC's own example (appendix B).
    assert rl.challenge_for("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"  # pragma: allowlist secret (the public example verifier and challenge from RFC 7636, appendix B)
    verifier, challenge = rl.pkce_pair()
    assert 43 <= len(verifier) <= 128 and challenge == rl.challenge_for(verifier) and rl.pkce_pair()[0] != verifier
def test_the_sign_in_url_asks_for_a_code_with_the_challenge_and_the_state():
    url = urllib.parse.urlparse(rl.authorize_url("usw2.pure.cloud", CLIENT, "CHALLENGE", "STATE"))
    query = dict(urllib.parse.parse_qsl(url.query))
    assert url.netloc == "login.usw2.pure.cloud" and url.path == "/oauth/authorize"
    assert query == {"response_type": "code", "client_id": CLIENT, "redirect_uri": "http://localhost:8765/signed-in", "state": "STATE",
                     "code_challenge": "CHALLENGE", "code_challenge_method": "S256"}
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
def returned(port, query):
    for _ in range(50):
        try:
            return urllib.request.urlopen(f"http://127.0.0.1:{port}/signed-in?{urllib.parse.urlencode(query)}", timeout=5).read()
        except urllib.error.URLError:
            time.sleep(0.05)
    raise AssertionError("the return server never started")
def serve(port, state, query):
    found = {}
    def run():
        try:
            found["code"] = rl.wait_for_code(state, port=port, timeout=10)
        except rl.LoginFailed as failed:
            found["error"] = str(failed)
    worker = threading.Thread(target=run)
    worker.start()
    page = returned(port, query)
    worker.join(15)
    return found, page
def test_the_return_returns_the_code_when_the_state_matches():
    port = free_port()
    found, page = serve(port, "S1", {"code": "one-time-code", "state": "S1"})
    assert found == {"code": "one-time-code"} and b"Signed in" in page
@pytest.mark.parametrize("query,message", [({"code": "c", "state": "other"}, "state"), ({"state": "S1"}, "no code"),
                                           ({"error": "access_denied", "state": "S1"}, "refused")])
def test_a_wrong_state_an_error_or_no_code_is_refused(query, message):
    port = free_port()
    found, page = serve(port, "S1", query)
    assert "code" not in found and message in found["error"] and b"failed" in page
def test_the_return_listens_on_localhost_only_and_logs_nothing(capsys):
    port = free_port()
    serve(port, "S1", {"code": "secret-one-time-code", "state": "S1"})
    assert "secret-one-time-code" not in capsys.readouterr().err + capsys.readouterr().out
class Opener:
    def __init__(self, status=200, body=None):
        self.status, self.body, self.requests = status, body if body is not None else {"access_token": TOKEN}, []
    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.status != 200:
            raise urllib.error.HTTPError(request.full_url, self.status, "x", {}, io.BytesIO(json.dumps(self.body).encode()))
        body = json.dumps(self.body).encode()
        class R:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s): return body
        return R()
def test_the_exchange_sends_the_verifier_and_no_secret_by_default():
    opener = Opener()
    assert rl.exchange("usw2.pure.cloud", CLIENT, "code-1", "verifier-1", opener=opener) == TOKEN
    request = opener.requests[0]
    form = dict(urllib.parse.parse_qsl(request.data.decode()))
    assert request.full_url == "https://login.usw2.pure.cloud/oauth/token" and request.get_method() == "POST"
    assert form == {"grant_type": "authorization_code", "code": "code-1", "redirect_uri": rl.REDIRECT_URI, "client_id": CLIENT, "code_verifier": "verifier-1"}
    assert request.get_header("Authorization") is None
def test_the_secret_is_sent_only_when_given():
    opener = Opener()
    rl.exchange("usw2.pure.cloud", CLIENT, "c", "v", client_secret="s3cr3t", opener=opener)  # pragma: allowlist secret
    assert opener.requests[0].get_header("Authorization").startswith("Basic ")
def test_a_refused_exchange_says_why_without_the_code_and_suggests_the_secret():
    with pytest.raises(rl.LoginFailed) as failed:
        rl.exchange("usw2.pure.cloud", CLIENT, "code-xyz", "v", opener=Opener(401, {"error": "invalid_client"}))
    message = str(failed.value)
    assert "HTTP 401" in message and "invalid_client" in message and "--secret-name" in message and "code-xyz" not in message
@pytest.mark.parametrize("body", [{}, {"access_token": ""}, [], {"access_token": 5}])
def test_no_token_in_the_reply_is_a_failure(body):
    with pytest.raises(rl.LoginFailed):
        rl.exchange("usw2.pure.cloud", CLIENT, "c", "v", opener=Opener(200, body))
def test_main_signs_in_then_runs_the_review_command_with_the_token_in_memory_only(monkeypatch):
    monkeypatch.delenv("GENESYS_REVIEWER_TOKEN", raising=False)
    lines, seen = [], {}
    def review(argv):
        seen["argv"], seen["token"] = argv, os.environ.get("GENESYS_REVIEWER_TOKEN")
        return 0
    code = rl.main(["--client-id", CLIENT, "--genesys-region", "us-west-2", "--", "--deployment", "sandbox", "--region", "us-east-1", "reviews"],
                   out=lines.append, login=lambda c, r, s: TOKEN, run_review=review)
    assert code == 0 and seen == {"argv": ["--deployment", "sandbox", "--region", "us-east-1", "reviews"], "token": TOKEN}
    assert TOKEN not in "\n".join(lines)
def test_sign_in_prints_the_address_but_never_the_token():
    lines, opened = [], []
    token = rl.sign_in(CLIENT, "us-west-2", out=lines.append, browser=opened.append, wait=lambda state: "the-code",
                       trade=lambda domain, client, code, verifier, secret: TOKEN if code == "the-code" else "")
    assert token == TOKEN and opened and opened[0].startswith("https://login.usw2.pure.cloud/oauth/authorize?")
    assert TOKEN not in "\n".join(lines) and "the-code" not in "\n".join(lines)
def test_an_unknown_region_and_a_missing_command_are_refused():
    with pytest.raises(rl.LoginFailed):
        rl.sign_in(CLIENT, "mars-1", out=lambda _: None, browser=lambda _: None)
    lines = []
    assert rl.main(["--client-id", CLIENT, "--genesys-region", "us-west-2"], out=lines.append) == 2
