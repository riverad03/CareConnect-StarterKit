"""Load this module's JSON schemas, from the module folder or from a deployed package."""
from __future__ import annotations
import json
from functools import lru_cache
from pathlib import Path
def _schemas_dir() -> Path:
    here = Path(__file__).resolve()
    # Package: <root>/investigation/schemas.py -> <root>/schemas. Module folder: src/investigation -> ../../schemas.
    for candidate in (here.parent.parent / "schemas", here.parent.parent.parent / "schemas"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("schemas folder not found next to the investigation package")
@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_schemas_dir() / f"{name}.schema.json").read_text(encoding="utf-8"))
