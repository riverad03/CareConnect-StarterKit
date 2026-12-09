"""Store the Genesys Cloud OAuth client in the module's Secrets Manager secret.

Usage (from the module folder, or a copy of it):
    PYTHONPATH=src:lib python3 -m governance.set_secret --secret-name careconnect/demo/genesys-oauth \\
        --region us-west-2 [--from-env] [--verify-region us-west-2]

--from-env reads GENESYSCLOUD_OAUTHCLIENT_ID and GENESYSCLOUD_OAUTHCLIENT_SECRET;
otherwise you're prompted (the secret isn't echoed). --verify-region requests
a client-credentials token from that Genesys Cloud region before storing.

Terraform creates the secret but never its value, so the credentials don't
end up in Terraform state. Nothing here prints the values.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

# Genesys Cloud region -> login/API domain, from the vendored shared helper.
from careconnect_lib.genesys import DOMAINS

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SECRET = re.compile(r"^[A-Za-z0-9_~.-]{20,100}$")


def validate(client_id: str, client_secret: str) -> list[str]:
    problems = []
    if not UUID.match(client_id or ""):
        problems.append("client ID must be a Genesys Cloud OAuth client ID (a lowercase UUID)")
    if not SECRET.match(client_secret or ""):
        problems.append("client secret has an unexpected format")
    return problems


def verify_login(region: str, client_id: str, client_secret: str) -> tuple[bool, str]:
    """Request a client-credentials token. Returns (ok, short reason). Never returns credential values."""
    # This is where Genesys Cloud and AWS meet: the Genesys Cloud OAuth client is
    # checked against Genesys Cloud login here, then stored in AWS Secrets Manager,
    # where every module's Lambda functions read it at runtime (never in Terraform state).
    domain = DOMAINS.get(region)
    if not domain:
        return False, f"unknown Genesys Cloud region '{region}'"
    auth = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    request = urllib.request.Request(
        f"https://login.{domain}/oauth/token",
        data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(),
        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - fixed https host
            return ("access_token" in json.load(response)), "ok"
    except urllib.error.HTTPError as exc:
        return False, f"Genesys Cloud login failed (HTTP {exc.code})"
    except urllib.error.URLError:
        return False, "couldn't reach Genesys Cloud"


def store(secret_name: str, client_id: str, client_secret: str, client=None) -> str:
    import boto3

    sm = client or boto3.client("secretsmanager")
    response = sm.put_secret_value(
        SecretId=secret_name, SecretString=json.dumps({"client_id": client_id, "client_secret": client_secret}),
    )
    return response["VersionId"]


def main(argv: list[str], client=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--secret-name", required=True)
    parser.add_argument("--region", help="AWS Region of the secret (default: your AWS configuration)")
    parser.add_argument("--from-env", action="store_true", help="read GENESYSCLOUD_OAUTHCLIENT_ID and _SECRET")
    parser.add_argument("--verify-region", help="Genesys Cloud region to test the login against before storing")
    args = parser.parse_args(argv)

    if args.from_env:
        client_id = os.environ.get("GENESYSCLOUD_OAUTHCLIENT_ID", "")
        client_secret = os.environ.get("GENESYSCLOUD_OAUTHCLIENT_SECRET", "")
    else:
        client_id = input("Genesys Cloud OAuth client ID: ").strip()
        client_secret = getpass.getpass("Client secret (not shown): ").strip()

    problems = validate(client_id, client_secret)
    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1
    if args.verify_region:
        ok, reason = verify_login(args.verify_region, client_id, client_secret)
        if not ok:
            print(f"error: {reason}; nothing stored", file=sys.stderr)
            return 1
        print(f"Genesys Cloud login ok ({args.verify_region})")

    if client is None and args.region:
        import boto3

        client = boto3.client("secretsmanager", region_name=args.region)
    try:
        store(args.secret_name, client_id, client_secret, client)
    except Exception as exc:  # noqa: BLE001 - report the AWS error code only
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", type(exc).__name__)
        print(f"error: couldn't store {args.secret_name} ({code}). Deploy the module first and check the AWS Region.", file=sys.stderr)
        return 1
    print(f"stored new version for {args.secret_name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
