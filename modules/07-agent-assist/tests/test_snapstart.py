"""SnapStart priming for the suggest function: no credentials and no calls go into the snapshot."""
from __future__ import annotations

import boto3
from botocore import UNSIGNED

from assist import suggest


def test_priming_creates_only_unsigned_clients_and_makes_no_call(monkeypatch):
    created = []

    class Recorder:
        def __getattr__(self, name):  # any API call would land here
            raise AssertionError(f"priming called {name}")

    def client(service, config=None, **kwargs):
        created.append((service, config.signature_version if config else None, kwargs))
        return Recorder()

    monkeypatch.setattr(boto3, "client", client)
    monkeypatch.setattr(suggest, "packaged_scenario", lambda: None)
    suggest.prime_for_snapshot()
    assert [c[0] for c in created] == list(suggest.SDK_SERVICES)
    assert all(sig is UNSIGNED and not kw for _, sig, kw in created)   # no credentials resolved or passed


def test_priming_loads_every_schema_the_handler_validates():
    for name in suggest.SCHEMAS:
        assert suggest.schema(name)["type"] == "object"
