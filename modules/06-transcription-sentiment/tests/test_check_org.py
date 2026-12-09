"""The deploy-time org check reads the transcription settings and never writes."""

from __future__ import annotations

import io
import json

import pytest

from transcripts import check_org


class Recorder:
    def __init__(self, settings):
        self.settings = settings
        self.methods = []

    def __call__(self, request, timeout):
        self.methods.append(request.get_method())
        body = {"access_token": "t"} if "oauth/token" in request.full_url else self.settings
        return io.BytesIO(json.dumps(body).encode())


@pytest.fixture(autouse=True)
def genesys_env(monkeypatch):
    monkeypatch.setenv("GENESYSCLOUD_REGION", "us-west-2")
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_ID", "id")
    monkeypatch.setenv("GENESYSCLOUD_OAUTHCLIENT_SECRET", "unused-in-tests")


@pytest.mark.parametrize("settings, expected", [
    ({"transcription": "EnabledQueueFlow", "lowLatencyTranscriptionEnabled": True}, []),
    ({"transcription": "EnabledGlobally", "lowLatencyTranscriptionEnabled": True}, []),
    ({"transcription": "Disabled", "lowLatencyTranscriptionEnabled": True}, ["voice transcription is 'Disabled'"]),
    ({"transcription": "EnabledQueueFlow", "lowLatencyTranscriptionEnabled": False}, ["low-latency transcription is off"]),
])
def test_problems(settings, expected):
    recorder = Recorder(settings)
    assert check_org.problems(check_org.settings(opener=recorder)) == expected
    assert recorder.methods == ["POST", "GET"]   # login, then read; nothing is changed
