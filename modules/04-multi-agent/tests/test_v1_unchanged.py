"""Guard for the v1 contract (spec 04-evidence-investigation, T01).
The evidence-investigation work is additive. These files are the v1 A2A and data
action contracts and the two pieces of agent code the spec says to preserve
(`rules.decide` and the explanation fallback). If one changes, this test fails
so the change is a conscious one: update the hash here in the same commit and
say why in the commit message.
Self-contained: it reads only files inside this module, so it passes in a copy (E2).
"""
from __future__ import annotations
import hashlib
from pathlib import Path
import pytest
MODULE = Path(__file__).resolve().parent.parent
# The values are SHA-256 digests of public repo files, not secrets (hence the allowlist markers).
V1_FILES = {
    "schemas/ai_entry_point.request.schema.json": "f5f22e8f69910415ce3a7d157aa1d5b01d6af53b5c4e76d5ff703804647ac26e",  # pragma: allowlist secret
    "schemas/ai_entry_point.response.schema.json": "e13f2a2eca647a54ae2608e3209741e1d91c684d5d77bcd5a27e3c388195f093",  # pragma: allowlist secret
    "schemas/check_prior_authorization.input.schema.json": "68d135852c168911abf0957b0e03d4e004c7d4da11bb196358f0d0aec0f3cbd5",  # pragma: allowlist secret
    "schemas/check_prior_authorization.output.schema.json": "8a30ac7e0d406484dff3f649f5fd2093eb9dce7ad2f91e241ae8e20e06ec2e07",  # pragma: allowlist secret
    "schemas/pa_request.schema.json": "ac88f54587ceb8a489210bda1f30b3836b20fff3b5a33dbe6c4501b1df3eccb6",  # pragma: allowlist secret
    "schemas/pa_result.schema.json": "1f6e76555b79a2a68042a15dd9c7aea4ccaf406eb008cafe54c29bd84c8ddad9",  # pragma: allowlist secret
    "src/agent/rules.py": "67c75abcde89d9a037b7b6b16ec0fce42ac8714b71fc9ed9efbe32185c23a51a",  # pragma: allowlist secret
    "src/agent/explain.py": "9c4bf949a1cfb4dbe8633dcbb7e9f03b02d0d0f109bc0230c81de38ad4e731cc",  # pragma: allowlist secret
}
@pytest.mark.parametrize("relative", sorted(V1_FILES))
def test_v1_file_is_unchanged(relative: str) -> None:
    digest = hashlib.sha256((MODULE / relative).read_bytes()).hexdigest()
    assert digest == V1_FILES[relative], f"{relative} changed: v1 contracts and preserved code are frozen"
