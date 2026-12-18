"""Sign in to Genesys Cloud as the reviewer (Code Authorization with PKCE), then run one review command with that token.
Run from the module folder:
    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt python -m investigation.reviewer_login \\
        --client-id <id> --genesys-region <region> -- --deployment <d> --region <aws-region> <reviews | view ... | decide ...>
Everything after "--" is investigation.try_it's command line (reviews, view, decide).
What happens:
1. It opens your browser at Genesys Cloud's sign-in page for the OAuth client (grant type Code Authorization / PKCE, redirect URI
   http://localhost:8765/signed-in). You sign in as yourself.
2. Genesys Cloud sends a one-time code back to http://localhost:8765/signed-in. Only that one request is served, and only on
   127.0.0.1. The state value must match, so a stray or forged redirect is refused (the return path is the OAuth redirect URI, set on the Genesys Cloud client).
3. The code is exchanged for a short-lived access token with the PKCE verifier (no client secret is needed). If your OAuth client
   does require its secret, store it in AWS Secrets Manager yourself and pass --secret-name: it is read there, never typed here.
4. The token is held in this process only (never printed, logged or written to a file) and the review command runs with it.
Your browser usually stays signed in, so later runs need at most one click.
"""
from __future__ import annotations
import argparse
import base64
import hashlib
import http.server
import json
import secrets
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Callable, Optional
from careconnect_lib.genesys import DOMAINS
PORT = 8765
REDIRECT_URI = f"http://localhost:{PORT}/signed-in"
TIMEOUT_SECONDS = 180
class LoginFailed(RuntimeError):
    """The sign-in didn't produce a token. The message is safe to print: it never holds a code, a token or a secret."""
def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge), as in RFC 7636."""
    verifier = secrets.token_urlsafe(64)[:96]
    return verifier, challenge_for(verifier)
def challenge_for(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
def authorize_url(domain: str, client_id: str, challenge: str, state: str) -> str:
    query = urllib.parse.urlencode({"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT_URI, "state": state,
                                    "code_challenge": challenge, "code_challenge_method": "S256"})
    return f"https://login.{domain}/oauth/authorize?{query}"
def wait_for_code(expected_state: str, port: int = PORT, timeout: float = TIMEOUT_SECONDS) -> str:
    """Serve exactly one /signed-in request on 127.0.0.1 and return its code. Raises LoginFailed on a bad or missing reply."""
    result: dict = {}
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the standard library's name
            url = urllib.parse.urlparse(self.path)
            query = urllib.parse.parse_qs(url.query)
            if url.path != "/signed-in":
                self.send_response(404)
                self.end_headers()
                return
            if query.get("state", [""])[0] != expected_state:
                result["error"] = "the sign-in reply didn't match this request (state)"
            elif "error" in query:
                result["error"] = f"Genesys Cloud refused the sign-in ({query['error'][0][:60]})"
            elif query.get("code"):
                result["code"] = query["code"][0]
            else:
                result["error"] = "the sign-in reply had no code"
            body = b"Signed in. You can close this tab." if "code" in result else b"Sign-in failed. Check the terminal."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args):  # the request line holds the code: never log it
            pass
    server = http.server.HTTPServer(("127.0.0.1", port), Handler)
    server.timeout = timeout
    worker = threading.Thread(target=server.handle_request, daemon=True)
    worker.start()
    worker.join(timeout + 5)
    server.server_close()
    if "code" in result:
        return result["code"]
    raise LoginFailed(result.get("error", "no sign-in within the time limit"))
def exchange(domain: str, client_id: str, code: str, verifier: str, client_secret: Optional[str] = None,
             opener: Callable[..., Any] = urllib.request.urlopen) -> str:
    """Trade the one-time code for an access token. Returns the token; raises LoginFailed with a safe message."""
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI, "client_id": client_id, "code_verifier": verifier}
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if client_secret:
        headers["Authorization"] = "Basic " + base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    request = urllib.request.Request(f"https://login.{domain}/oauth/token", data=urllib.parse.urlencode(form).encode(), headers=headers, method="POST")
    try:
        with opener(request, timeout=20) as response:  # nosec B310 - fixed https URL of the configured Genesys Cloud region
            body = json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            reason = str(json.loads(error.read() or b"{}").get("error", ""))[:60]
        except ValueError:
            reason = ""
        hint = " This client may need its secret: store it in Secrets Manager and pass --secret-name." if reason in ("invalid_client", "unauthorized_client") and not client_secret else ""
        raise LoginFailed(f"the token exchange was refused (HTTP {error.code}{', ' + reason if reason else ''}).{hint}") from None
    token = body.get("access_token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        raise LoginFailed("the token exchange returned no access token")
    return token
def read_secret(name: str, region: Optional[str]) -> str:
    import boto3
    return boto3.client("secretsmanager", region_name=region).get_secret_value(SecretId=name)["SecretString"]
def sign_in(client_id: str, genesys_region: str, client_secret: Optional[str] = None, out: Callable[[str], None] = print,
            browser: Callable[[str], Any] = webbrowser.open, wait: Callable[[str], str] = wait_for_code,
            trade: Callable[..., str] = exchange) -> str:
    if genesys_region not in DOMAINS:
        raise LoginFailed("unknown Genesys Cloud region")
    domain = DOMAINS[genesys_region]
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    url = authorize_url(domain, client_id, challenge, state)
    out("Opening your browser to sign in to Genesys Cloud. If it doesn't open, paste this address into it:")
    out(url)                                       # holds the client ID, the challenge and the state: none of them is a secret
    browser(url)
    code = wait(state)
    token = trade(domain, client_id, code, verifier, client_secret)
    out("Signed in.")
    return token
def main(argv: Optional[list[str]] = None, out: Callable[[str], None] = print, login: Callable[..., str] = sign_in,
         run_review: Optional[Callable[[list[str]], int]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" not in argv:
        out('put the review command after "--", for example: -- --deployment sandbox --region us-east-1 reviews')
        return 2
    split = argv.index("--")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--genesys-region", required=True)
    parser.add_argument("--secret-name", help="Secrets Manager secret holding this client's secret, only if Genesys Cloud requires it")
    parser.add_argument("--aws-region", help="AWS Region of that secret")
    args = parser.parse_args(argv[:split])
    secret = read_secret(args.secret_name, args.aws_region) if args.secret_name else None
    try:
        token = login(args.client_id, args.genesys_region, secret)
    except LoginFailed as failed:
        out(f"sign-in failed: {failed}")
        return 1
    import os
    os.environ["GENESYS_REVIEWER_TOKEN"] = token     # this process only; try_it reads it from here and never prints it
    if run_review is None:
        from . import try_it
        run_review = try_it.main
    return run_review(argv[split + 1:])
if __name__ == "__main__":
    sys.exit(main())
