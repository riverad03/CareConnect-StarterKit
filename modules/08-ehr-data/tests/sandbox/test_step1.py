"""Sandbox tests: call the deployed data actions through Genesys Cloud (evals E5 step 1, E12).

Opt-in. They exercise the full path: Genesys Cloud -> assume role -> Lambda -> DynamoDB.

    export CARECONNECT_SANDBOX=1
    source ../../scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>   # or set GENESYSCLOUD_* yourself
    # A loaded patient whose name and birth date match two records, and the postal code that tells them apart:
    export CARECONNECT_TEST_FAMILY_NAME=... CARECONNECT_TEST_BIRTH_DATE=YYYY-MM-DD CARECONNECT_TEST_POSTAL_CODE=...
    pytest tests/sandbox -m sandbox

Data action IDs come from `terraform -chdir=infra output -json`. The OAuth
client needs permission to execute data actions (integrations:action:execute).
Nothing here prints patient values.
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import time
import urllib.parse
import urllib.request
from base64 import b64encode
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.sandbox,
    pytest.mark.skipif(os.environ.get("CARECONNECT_SANDBOX") != "1", reason="set CARECONNECT_SANDBOX=1 to run against a sandbox"),
]

# Genesys Cloud region -> API domain, from the vendored shared helper.
from careconnect_lib.genesys import DOMAINS  # noqa: E402

INFRA = Path(__file__).resolve().parents[2] / "infra"


@pytest.fixture(scope="module")
def genesys():
    region = os.environ["GENESYSCLOUD_REGION"]
    domain = DOMAINS[region]
    credentials = f"{os.environ['GENESYSCLOUD_OAUTHCLIENT_ID']}:{os.environ['GENESYSCLOUD_OAUTHCLIENT_SECRET']}"
    request = urllib.request.Request(
        f"https://login.{domain}/oauth/token",
        data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(),
        headers={"Authorization": "Basic " + b64encode(credentials.encode()).decode(),
                 "Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - fixed https host
        token = json.load(response)["access_token"]
    outputs = json.loads(subprocess.run(["terraform", f"-chdir={INFRA}", "output", "-json"],
                                        capture_output=True, text=True, check=True).stdout)
    return {"api": f"https://api.{domain}", "token": token, "actions": outputs["data_action_ids"]["value"]}


def execute(genesys, operation: str, payload: dict) -> tuple[dict, float]:
    action_id = genesys["actions"][operation]
    request = urllib.request.Request(
        f"{genesys['api']}/api/v2/integrations/actions/{action_id}/execute",
        data=json.dumps(payload).encode(), method="POST",
        headers={"Authorization": f"Bearer {genesys['token']}", "Content-Type": "application/json"},
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
        body = json.load(response)
    return body, (time.perf_counter() - started) * 1000


@pytest.fixture(scope="module")
def factors():
    return {
        "family_name": os.environ["CARECONNECT_TEST_FAMILY_NAME"],
        "birth_date": os.environ["CARECONNECT_TEST_BIRTH_DATE"],
    }


def test_primary_factors_give_multiple_matches(genesys, factors):
    body, _ = execute(genesys, "verify_patient", factors)
    assert body["status"] == "multiple_matches"
    assert body["needs_disambiguation"] is True
    assert "patient_ref" not in body


def test_disambiguation_matches_and_context_is_minimal(genesys, factors):
    body, _ = execute(genesys, "verify_patient", {**factors, "postal_code": os.environ["CARECONNECT_TEST_POSTAL_CODE"]})
    assert body["status"] == "matched"
    context, _ = execute(genesys, "get_patient_context", {"patient_ref": body["patient_ref"]})
    assert context["status"] == "ok"
    assert set(context) <= {"status", "first_name", "preferred_language", "active_medication_count", "upcoming_appointment_count"}


def test_unknown_patient_is_not_found(genesys):
    body, _ = execute(genesys, "verify_patient", {"family_name": "Nobodyhere", "birth_date": "1900-01-01"})
    assert body == {"status": "not_found", "reason_code": "not_found", "needs_disambiguation": False}


def test_write_actions_absent_while_disabled(genesys):
    outputs = json.loads(subprocess.run(["terraform", f"-chdir={INFRA}", "output", "-json"],
                                        capture_output=True, text=True, check=True).stdout)
    if not outputs["write_operations_enabled"]["value"]:
        assert "confirm_change" not in genesys["actions"]


def test_p95_latency_under_1500_ms(genesys, factors):  # E12
    timings = [execute(genesys, "verify_patient", factors)[1] for _ in range(20)]
    p95 = statistics.quantiles(timings, n=20)[-1]
    print(f"verify_patient via Genesys Cloud: p50 {statistics.median(timings):.0f} ms, p95 {p95:.0f} ms")
    assert p95 <= 1500
