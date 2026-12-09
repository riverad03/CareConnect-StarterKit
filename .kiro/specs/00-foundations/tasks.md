# Tasks: 00-foundations (Slice 1)

Implements `design.md`. Each task lists the requirements it covers. Tasks are done when their tests pass and `uv run scripts/check_all.py` is green.

Status 27 Oct 2026: all tasks done. 99 tests pass; all 13 checks in `check_all.py` pass locally. CI has not run on GitHub yet (no remote).

- [x] 1. Tooling baseline
  - [x] 1.1 Root `pyproject.toml` (tooling only) pinning Python 3.12 and every tool with `==`; `uv.lock`; `.venv` recreated with `uv sync`
  - [x] 1.2 `.gitignore` for `*.auto.tfvars.json` and Terraform state
  - _Requirements: 8.3_

- [x] 2. Parameters
  - [x] 2.1 `params/schema.json`, `params/example.yaml`, `params/capabilities.yaml`
  - [x] 2.2 `scripts/params.py validate` with field-path errors, secret detection (no value echo) and unbuilt-path checks
  - [x] 2.3 `scripts/params.py to-tfvars --module` filtered by the module manifest
  - [x] 2.4 Tests (`scripts/tests/test_params.py`)
  - _Requirements: 1.1–1.6_

- [x] 3. Module manifest
  - [x] 3.1 `scripts/schemas/module.schema.json`
  - [x] 3.2 `scripts/check_manifests.py`
  - [x] 3.3 Tests (`scripts/tests/test_manifests_and_readmes.py`)
  - _Requirements: 2.1–2.3_

- [x] 4. README template and check
  - [x] 4.1 `scripts/templates/module-README.md`
  - [x] 4.2 `scripts/check_readmes.py`
  - [x] 4.3 Tests
  - _Requirements: 3.1–3.2_

- [x] 5. Shared helpers, vendoring and isolation
  - [x] 5.1 `shared/python/careconnect_lib/config.py` and `logs.py` with tests (`shared/python/tests/`)
  - [x] 5.2 `scripts/sync_helpers.py` with `--check`
  - [x] 5.3 `scripts/check_isolation.py`
  - [x] 5.4 `scripts/copy_out.py`
  - [x] 5.5 Tests (`scripts/tests/test_vendoring_and_isolation.py`)
  - _Requirements: 4.1–4.5_

- [x] 6. Contracts check
  - [x] 6.1 `scripts/check_contracts.py` (schemas valid; examples validate; `*.invalid.*` examples must fail; every schema needs a valid example)
  - [x] 6.2 Tests
  - _Requirements: 6.2 (E6)_

- [x] 7. Scenario pack v1 and synthetic data
  - [x] 7.1 `journey/careconnect-health/` layout
  - [x] 7.2 Pinned Synthea v4.0.0 (SHA-256 checked), fixed seeds, 20 patients (`data/generation.yaml`, `data/synthea.properties`)
  - [x] 7.3 `scripts/build_synthetic_data.py`
  - [x] 7.4 `data/fhir/*.json` generated and committed (448 KB); end-to-end regeneration verified byte-identical
  - [x] 7.5 Tests (`scripts/tests/test_synthetic_data.py`)
  - _Requirements: 5.1–5.5_

- [x] 8. Release-tier tools
  - [x] 8.1 `scripts/release/log_scan.py`
  - [x] 8.2 `scripts/release/teardown_scan.py`
  - [x] 8.3 `scripts/release/iam-policy.json`
  - [x] 8.4 Tests with moto
  - _Requirements: 7.1–7.3_

- [x] 9. CI
  - [x] 9.1 `.secrets.baseline` (5 entries, each reviewed as a false positive: secret *names*, the Synthea checksum, two FHIR URLs)
  - [x] 9.2 Custom Checkov policies `CKV_CC_1`/`CKV_CC_2` (no `*` in Allow actions) with fixture tests
  - [x] 9.3 `scripts/check_all.py`
  - [x] 9.4 `.github/workflows/ci.yml`
  - _Requirements: 6.1–6.5_

- [x] 10. Genesys credentials helper
  - [x] 10.1 `scripts/genesys_env.sh` (error paths tested; happy path needs a real secret)
  - _Requirements: 1.2_

- [x] 11. Contributor setup
  - [x] 11.1 Root README "Getting started"
  - _Requirements: 8.1–8.2_

- [x] 12. Verify
  - [x] 12.1 `uv run scripts/check_all.py` passes
  - [x] 12.2 Acceptance criteria coverage: automated tests cover 1.1–1.6, 2.1–2.3, 3.1–3.2, 4.1–4.5, 5.2–5.4, 6.2–6.4, 7.1–7.3. Manual or doc checks: 5.1 and 5.5 (pack layout and step content), 6.1 and 6.5 (workflow file, not yet run on GitHub), 8.1–8.3 (README and pins)
