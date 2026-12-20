"""Investigation settings (spec 04-evidence-investigation, tasks 1.7 and 1.8): off unless cleanly on."""
from __future__ import annotations
import pytest
from careconnect_lib import config
from investigation.settings import CAP_DEFAULTS, CAP_RANGES, Caps, Settings
NAMES = ("INVESTIGATION_ENABLED", "INVESTIGATION_VERIFIER_ENABLED", "INVESTIGATION_LIVE_CONNECTORS_ENABLED",
         "INVESTIGATION_CAP_TOOL_CALLS", "INVESTIGATION_CAP_MODEL_TURNS", "INVESTIGATION_CAP_SECONDS", "INVESTIGATION_CAP_TOKENS")
@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
def test_everything_is_off_by_default():
    assert Settings.from_env() == Settings(enabled=False, verifier_enabled=False, live_connectors_enabled=False, caps=Caps())
def test_default_caps_are_what_the_gold_set_needs():
    assert CAP_DEFAULTS == {"tool_calls": 14, "model_turns": 10, "seconds": 45, "tokens": 70000}
    assert Caps() == Caps(tool_calls=14, model_turns=10, seconds=45, tokens=70000)
def test_model_turns_go_up_to_16_and_no_further():
    assert Caps(model_turns=16).model_turns == 16
    with pytest.raises(ValueError):
        Caps(model_turns=17)
@pytest.mark.parametrize("value", ["true", "TRUE", " True ", "1", "yes", "on"])
def test_enabled_reads_a_clean_true(monkeypatch, value):
    monkeypatch.setenv("INVESTIGATION_ENABLED", value)
    settings = Settings.from_env()
    assert settings.enabled and not settings.verifier_enabled and not settings.live_connectors_enabled
@pytest.mark.parametrize("value", ["", "false", "0", "no", "off", "maybe", "tru", "2"])
def test_anything_else_is_off_and_never_raises(monkeypatch, value):
    monkeypatch.setenv("INVESTIGATION_ENABLED", value)
    assert Settings.from_env() == Settings()
def test_options_count_only_when_the_feature_is_on(monkeypatch):
    monkeypatch.setenv("INVESTIGATION_VERIFIER_ENABLED", "true")
    monkeypatch.setenv("INVESTIGATION_LIVE_CONNECTORS_ENABLED", "true")
    monkeypatch.setenv("INVESTIGATION_CAP_TOOL_CALLS", "99")      # out of range, but ignored while off
    assert Settings.from_env() == Settings()
    monkeypatch.setenv("INVESTIGATION_ENABLED", "false")
    assert Settings.from_env() == Settings()
def test_options_are_read_when_on(monkeypatch):
    for name, value in (("ENABLED", "true"), ("VERIFIER_ENABLED", "true"), ("CAP_TOOL_CALLS", "3"), ("CAP_MODEL_TURNS", "2"),
                        ("CAP_SECONDS", "30"), ("CAP_TOKENS", "5000")):
        monkeypatch.setenv(f"INVESTIGATION_{name}", value)
    assert Settings.from_env() == Settings(enabled=True, verifier_enabled=True, live_connectors_enabled=False,
                                           caps=Caps(tool_calls=3, model_turns=2, seconds=30, tokens=5000))
@pytest.mark.parametrize("name,value", [("INVESTIGATION_VERIFIER_ENABLED", "perhaps"), ("INVESTIGATION_CAP_SECONDS", "forever"),
                                        ("INVESTIGATION_CAP_TOKENS", "")])
def test_a_bad_option_while_on_is_a_configuration_error(monkeypatch, name, value):
    monkeypatch.setenv("INVESTIGATION_ENABLED", "true")
    monkeypatch.setenv(name, value or "x")
    with pytest.raises((config.MissingSetting, ValueError)):
        Settings.from_env()
@pytest.mark.parametrize("cap", sorted(CAP_RANGES))
def test_caps_refuse_values_outside_their_range(cap):
    low, high = CAP_RANGES[cap]
    for bad in (low - 1, high + 1, True, 1.5, "3"):
        with pytest.raises(ValueError, match=cap):
            Caps(**{cap: bad})
    assert getattr(Caps(**{cap: low}), cap) == low and getattr(Caps(**{cap: high}), cap) == high
def test_cap_ranges_match_the_parameters_schema():
    # Keep the code's limits and params/schema.json in step. Skipped in a copy of the module, where params/ doesn't exist.
    import json
    from pathlib import Path
    path = Path(__file__).resolve().parents[3] / "params" / "schema.json"
    if not path.exists():
        pytest.skip("not inside the CareConnect repo")
    caps = json.loads(path.read_text(encoding="utf-8"))["properties"]["investigation"]["properties"]["caps"]["properties"]
    for name, (low, high) in CAP_RANGES.items():
        assert (caps[name]["minimum"], caps[name]["maximum"], caps[name]["default"]) == (low, high, CAP_DEFAULTS[name])
