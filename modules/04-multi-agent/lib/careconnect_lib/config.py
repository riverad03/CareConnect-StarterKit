# GENERATED from shared/python/careconnect_lib/config.py by scripts/sync_helpers.py.
# Do not edit this copy. Edit the source in shared/ and re-run the sync.
"""Typed settings from environment variables.

Terraform sets a module's settings as Lambda environment variables. This helper
reads them and fails fast, naming the missing variable, so a misconfigured
deploy shows up on the first invocation instead of as a confusing error later.

Never put secret values in environment variables. Pass a Secrets Manager
secret *name* and read the value at runtime.
"""

from __future__ import annotations

import os

_MISSING = object()


class MissingSetting(RuntimeError):
    """Raised when a required environment variable isn't set."""


def get(name: str, default: object = _MISSING) -> str:
    """Return the variable's value, or the default. Raise MissingSetting if neither exists."""
    value = os.environ.get(name)
    if value is None or value == "":
        if default is _MISSING:
            raise MissingSetting(f"environment variable {name} is not set")
        return default  # type: ignore[return-value]
    return value


def get_bool(name: str, default: object = _MISSING) -> bool:
    raw = get(name, default)
    if isinstance(raw, bool):
        return raw
    lowered = str(raw).strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise MissingSetting(f"environment variable {name} must be true or false")


def get_int(name: str, default: object = _MISSING) -> int:
    raw = get(name, default)
    try:
        return int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise MissingSetting(f"environment variable {name} must be an integer") from None


def require(*names: str) -> dict[str, str]:
    """Read several required variables at once and report every missing one together."""
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        raise MissingSetting("environment variables not set: " + ", ".join(missing))
    return {n: os.environ[n] for n in names}
