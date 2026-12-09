"""set_secret.py validates input, can verify the login, stores the value, and never prints it (requirement 1.3)."""

from __future__ import annotations

import json

import boto3
import pytest
from moto import mock_aws

from governance import set_secret

CLIENT_ID = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"
FAKE_VALUE = "-".join(["Synthetic", "test", "value"]) + "_" + "x" * 20  # not a real credential
NAME = "careconnect/test/genesys-oauth"


@pytest.fixture
def secrets(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    with mock_aws():
        client = boto3.client("secretsmanager", region_name="us-west-2")
        client.create_secret(Name=NAME)  # Terraform creates the secret without a value
        yield client


@pytest.mark.parametrize("cid, sec, ok", [
    (CLIENT_ID, FAKE_VALUE, True),
    ("not-a-uuid", FAKE_VALUE, False),
    (CLIENT_ID, "short", False),
    (CLIENT_ID, "has spaces in it which is wrong", False),
])
def test_validate(cid, sec, ok):
    assert (set_secret.validate(cid, sec) == []) is ok


def test_from_env_stores_json(secrets, monkeypatch, capsys):
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_SECRET", FAKE_VALUE)
    assert set_secret.main(["--secret-name", NAME, "--from-env"], client=secrets) == 0
    stored = json.loads(secrets.get_secret_value(SecretId=NAME)["SecretString"])
    assert stored == {"client_id": CLIENT_ID, "client_secret": FAKE_VALUE}
    out = capsys.readouterr()
    assert FAKE_VALUE not in out.out + out.err and CLIENT_ID not in out.out + out.err


def test_failed_login_stores_nothing(secrets, monkeypatch, capsys):
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_SECRET", FAKE_VALUE)
    monkeypatch.setattr(set_secret, "verify_login", lambda *a: (False, "Genesys Cloud login failed (HTTP 400)"))
    assert set_secret.main(["--secret-name", NAME, "--from-env", "--verify-region", "us-west-2"], client=secrets) == 1
    with pytest.raises(secrets.exceptions.ResourceNotFoundException):
        secrets.get_secret_value(SecretId=NAME)
    assert FAKE_VALUE not in capsys.readouterr().err


def test_prompt_path(secrets, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: CLIENT_ID)
    monkeypatch.setattr(set_secret.getpass, "getpass", lambda prompt: FAKE_VALUE)
    assert set_secret.main(["--secret-name", NAME], client=secrets) == 0


def test_invalid_input_exits_1(secrets, monkeypatch):
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_ID", "nope")
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_SECRET", FAKE_VALUE)
    assert set_secret.main(["--secret-name", NAME, "--from-env"], client=secrets) == 1


def test_unknown_region():
    assert set_secret.verify_login("mars-1", CLIENT_ID, FAKE_VALUE) == (False, "unknown Genesys Cloud region 'mars-1'")


def test_missing_secret_reports_cleanly(secrets, monkeypatch, capsys):
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_SECRET", FAKE_VALUE)
    assert set_secret.main(["--secret-name", "careconnect/nope/genesys-oauth", "--from-env"], client=secrets) == 1
    err = capsys.readouterr().err
    assert "ResourceNotFoundException" in err and FAKE_VALUE not in err
