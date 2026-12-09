"""check_all.py runs module tests without CARECONNECT_* variables (00-module-contract Requirement 6.2)."""

from __future__ import annotations

import check_all


def test_sandbox_settings_are_removed(monkeypatch):
    monkeypatch.setenv("CARECONNECT_SANDBOX", "1")
    monkeypatch.setenv("CARECONNECT_TEST_FAMILY_NAME", "Testerson")
    monkeypatch.setenv("PATH_FOR_TEST", "kept")
    env = check_all.scrubbed_env()
    assert not any(k.startswith("CARECONNECT_") for k in env)
    assert env["PATH_FOR_TEST"] == "kept"
