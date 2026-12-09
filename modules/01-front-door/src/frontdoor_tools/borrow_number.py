#!/usr/bin/env python3
"""Demo only: lend an org phone number to CareConnect's voice entry, and give it back.

    python3 borrow_number.py take    --route "Existing Route" --number +18885550100
    python3 borrow_number.py restore --route "Existing Route" --number +18885550100

Terraform runs `take` before it creates CareConnect's call route and `restore`
after it destroys it (infra/voice.tf). Uses GENESYSCLOUD_OAUTHCLIENT_ID,
GENESYSCLOUD_OAUTHCLIENT_SECRET and GENESYSCLOUD_REGION, like the Genesys
provider. Standard library only; works on the Python 3.9 that macOS ships.

Prints route names and counts, never credentials. If the route doesn't exist
or doesn't hold the number, `take` changes nothing and says so; `restore` puts
the number back only if no other call route has it.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DOMAINS = {
    "us-east-1": "mypurecloud.com", "us-east-2": "use2.us-gov-pure.cloud", "us-west-2": "usw2.pure.cloud",
    "ca-central-1": "cac1.pure.cloud", "sa-east-1": "sae1.pure.cloud", "eu-west-1": "mypurecloud.ie",
    "eu-west-2": "euw2.pure.cloud", "eu-central-1": "mypurecloud.de", "eu-central-2": "euc2.pure.cloud",
    "ap-south-1": "aps1.pure.cloud", "ap-northeast-1": "mypurecloud.jp", "ap-northeast-2": "apne2.pure.cloud",
    "ap-northeast-3": "apne3.pure.cloud", "ap-southeast-2": "mypurecloud.com.au", "me-central-1": "mec1.pure.cloud",
}


class Api:
    def __init__(self) -> None:
        region = os.environ.get("GENESYSCLOUD_REGION", "")
        if region not in DOMAINS:
            sys.exit("borrow_number: set GENESYSCLOUD_REGION to a Genesys Cloud region")
        self.domain = DOMAINS[region]
        cred = f"{os.environ['GENESYSCLOUD_OAUTHCLIENT_ID']}:{os.environ['GENESYSCLOUD_OAUTHCLIENT_SECRET']}"
        request = urllib.request.Request(
            f"https://login.{self.domain}/oauth/token", data=b"grant_type=client_credentials",
            headers={"Authorization": "Basic " + base64.b64encode(cred.encode()).decode(),
                     "Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - fixed https host
            self.token = json.load(response)["access_token"]

    def call(self, method: str, path: str, body: object = None) -> dict:
        request = urllib.request.Request(
            f"https://api.{self.domain}{path}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                raw = response.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            sys.exit(f"borrow_number: {method} {path.split('?')[0]} failed (HTTP {exc.code})")

    def routes(self) -> list[dict]:
        return self.call("GET", "/api/v2/architect/ivrs?pageSize=200").get("entities", [])


def find(routes: list[dict], name: str) -> dict | None:
    return next((r for r in routes if r.get("name") == name), None)


def take(api: Api, route_name: str, number: str) -> None:
    route = find(api.routes(), route_name)
    if route is None or number not in (route.get("dnis") or []):
        print(f"borrow_number: '{route_name}' doesn't hold the number; nothing to take")
        return
    full = api.call("GET", f"/api/v2/architect/ivrs/{route['id']}")
    api.call("PUT", f"/api/v2/architect/ivrs/{route['id']}", {**full, "dnis": [d for d in full.get("dnis") or [] if d != number]})
    for _ in range(10):  # route updates take a few seconds to show
        time.sleep(3)
        if number not in (find(api.routes(), route_name) or {}).get("dnis", []):
            break
    print(f"borrow_number: took the number from '{route_name}'")


def restore(api: Api, route_name: str, number: str) -> None:
    # Terraform runs this right after deleting the route that borrowed the number,
    # and Genesys Cloud's route list can still show that route for a few seconds
    # (sandbox, 2 Nov 2026). Wait for it to clear before deciding.
    for _ in range(10):
        routes = api.routes()
        holder = next((r for r in routes if number in (r.get("dnis") or [])), None)
        if holder is None or holder.get("name") == route_name:
            break
        time.sleep(3)
    if holder is not None:
        if holder.get("name") == route_name:
            print(f"borrow_number: '{route_name}' already has the number")
        else:
            print(f"borrow_number: '{holder.get('name')}' still holds the number; not restoring")
        return
    route = find(routes, route_name)
    if route is None:
        print(f"borrow_number: route '{route_name}' not found; the number stays unassigned")
        return
    full = api.call("GET", f"/api/v2/architect/ivrs/{route['id']}")
    api.call("PUT", f"/api/v2/architect/ivrs/{route['id']}", {**full, "dnis": (full.get("dnis") or []) + [number]})
    print(f"borrow_number: gave the number back to '{route_name}'")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["take", "restore"])
    parser.add_argument("--route", required=True)
    parser.add_argument("--number", required=True)
    args = parser.parse_args(argv)
    api = Api()
    (take if args.action == "take" else restore)(api, args.route, args.number)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
