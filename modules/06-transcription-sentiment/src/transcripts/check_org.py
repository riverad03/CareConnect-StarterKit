#!/usr/bin/env python3
"""Read-only check, run at deploy: does the org allow queue-level, low-latency voice transcription?

    python3 check_org.py      # exit 0 if ready, 1 with instructions if not

Uses GENESYSCLOUD_OAUTHCLIENT_ID, GENESYSCLOUD_OAUTHCLIENT_SECRET and
GENESYSCLOUD_REGION, like the Genesys provider. Never changes anything: the
setting is shared by every queue in the org, so it's an admin's decision.
Standard library only; works on the Python 3.9 that macOS ships.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request

DOMAINS = {
    "us-east-1": "mypurecloud.com", "us-east-2": "use2.us-gov-pure.cloud", "us-west-2": "usw2.pure.cloud",
    "ca-central-1": "cac1.pure.cloud", "sa-east-1": "sae1.pure.cloud", "eu-west-1": "mypurecloud.ie",
    "eu-west-2": "euw2.pure.cloud", "eu-central-1": "mypurecloud.de", "eu-central-2": "euc2.pure.cloud",
    "ap-south-1": "aps1.pure.cloud", "ap-northeast-1": "mypurecloud.jp", "ap-northeast-2": "apne2.pure.cloud",
    "ap-northeast-3": "apne3.pure.cloud", "ap-southeast-2": "mypurecloud.com.au", "me-central-1": "mec1.pure.cloud",
}
ALLOWED = ("EnabledQueueFlow", "EnabledGlobally")
HOW_TO = ("In Genesys Cloud: Admin > Quality > Speech and Text Analytics > Settings. Set Voice Transcription to "
          "'Enabled based on queue configuration or flow action' and turn on Low Latency Transcription. "
          "Also make sure call recording is on for your trunk (transcription needs it).")


def settings(opener=urllib.request.urlopen) -> dict:
    region = os.environ.get("GENESYSCLOUD_REGION", "")
    if region not in DOMAINS:
        raise SystemExit("check_org: set GENESYSCLOUD_REGION to a Genesys Cloud region")
    domain = DOMAINS[region]
    cred = f"{os.environ['GENESYSCLOUD_OAUTHCLIENT_ID']}:{os.environ['GENESYSCLOUD_OAUTHCLIENT_SECRET']}"
    login = urllib.request.Request(f"https://login.{domain}/oauth/token", data=b"grant_type=client_credentials",
                                   headers={"Authorization": "Basic " + base64.b64encode(cred.encode()).decode(),
                                            "Content-Type": "application/x-www-form-urlencoded"})
    with opener(login, timeout=15) as response:
        token = json.load(response)["access_token"]
    request = urllib.request.Request(f"https://api.{domain}/api/v2/routing/settings/transcription",
                                     headers={"Authorization": f"Bearer {token}"})
    with opener(request, timeout=15) as response:
        return json.load(response)


def problems(current: dict) -> list[str]:
    found = []
    if current.get("transcription") not in ALLOWED:
        found.append(f"voice transcription is '{current.get('transcription')}'")
    if not current.get("lowLatencyTranscriptionEnabled"):
        found.append("low-latency transcription is off")
    return found


def main() -> int:
    try:
        found = problems(settings())
    except urllib.error.HTTPError as exc:
        print(f"check_org: couldn't read the transcription settings (HTTP {exc.code}); the OAuth client needs "
              "Routing > Transcription Settings > View", file=sys.stderr)
        return 1
    if found:
        print("check_org: this org isn't ready for module 06: " + "; ".join(found) + ".\n" + HOW_TO, file=sys.stderr)
        return 1
    print("check_org: voice transcription and low latency are on")
    return 0


if __name__ == "__main__":
    sys.exit(main())
