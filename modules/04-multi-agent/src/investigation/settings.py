"""Evidence investigation settings, read from environment variables Terraform sets.
Everything is off unless INVESTIGATION_ENABLED is exactly a true value. A missing or
unreadable flag means off: the feature fails closed, and the existing check keeps working.
"""
from __future__ import annotations
from dataclasses import dataclass
from careconnect_lib import config
CAP_RANGES = {"tool_calls": (1, 20), "model_turns": (1, 16), "seconds": (5, 120), "tokens": (1000, 200000)}
CAP_DEFAULTS = {"tool_calls": 14, "model_turns": 10, "seconds": 45, "tokens": 70000}   # what the gold set needs (December 2026)
@dataclass(frozen=True)
class Caps:
    tool_calls: int = CAP_DEFAULTS["tool_calls"]
    model_turns: int = CAP_DEFAULTS["model_turns"]
    seconds: int = CAP_DEFAULTS["seconds"]
    tokens: int = CAP_DEFAULTS["tokens"]
    def __post_init__(self) -> None:
        for name, (low, high) in CAP_RANGES.items():
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ValueError(f"cap {name} must be a whole number from {low} to {high}")
@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    verifier_enabled: bool = False
    live_connectors_enabled: bool = False
    caps: Caps = Caps()
    @classmethod
    def from_env(cls) -> "Settings":
        """Off for anything but a clean 'true'. The other options count only when the feature is on."""
        try:
            enabled = config.get_bool("INVESTIGATION_ENABLED", "false")
        except config.MissingSetting:
            return cls()
        if not enabled:
            return cls()
        # Enabled: a bad option or cap is a configuration error, not something to guess around.
        return cls(enabled=True,
                   verifier_enabled=config.get_bool("INVESTIGATION_VERIFIER_ENABLED", "false"),
                   live_connectors_enabled=config.get_bool("INVESTIGATION_LIVE_CONNECTORS_ENABLED", "false"),
                   caps=Caps(**{name: config.get_int(f"INVESTIGATION_CAP_{name.upper()}", default)
                                for name, default in CAP_DEFAULTS.items()}))
