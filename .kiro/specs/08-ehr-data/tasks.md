# Tasks: 08-ehr-data (Slice 1)

Implements `design.md`. Done when its tests pass and `uv run scripts/check_all.py` is green. Sandbox tasks need a sandbox Genesys org and AWS account.

Status 27 Oct 2026: tasks 1–7 done, plus the sandbox test code (8.1). Module tests: 120 pass (5 sandbox tests skip until enabled). Repo tests: 108 pass. All 13 checks pass, including Terraform validate, Checkov (0 failures; every skip has a written reason) and copy-out. Not yet deployed.

- [x] 1. Foundations changes
  - [x] 1.1 `params/schema.json`: optional `genesys.org_id`
  - [x] 1.2 Manifest schema and `params.py to-tfvars`: `scenario_inputs` resolved from the selected pack
  - [x] 1.3 `check_contracts.py`: schema names that contain dots (`<op>.input`)
  - [x] 1.4 Tests for 1.1–1.3
  - _Requirements: 2.5, 5.3, 9.7_

- [x] 2. EHR interface
  - [x] 2.1 Input and output JSON Schemas for the 7 operations (14 schemas), portable subset only
  - [x] 2.2 Valid and invalid examples for every schema (35)
  - [x] 2.3 Portability and no-identifying-fields tests (`test_validation_and_contracts.py`)
  - _Requirements: 1.1–1.4, 5.1_

- [x] 3. Core logic
  - [x] 3.1 `validation.py`, agreeing with `jsonschema` on every example
  - [x] 3.2 `matching.py`
  - [x] 3.3 `slots.py` (DST tested)
  - [x] 3.4 `fhir.py`
  - _Requirements: 2.4, 2.5, 9.6, 9.7_

- [x] 4. Backend and operations
  - [x] 4.1 `backends/base.py`, `backends/dynamodb.py`
  - [x] 4.2 `operations.py`
  - [x] 4.3 `handler.py`
  - [x] 4.4 `test_operations.py`, `test_handler.py`, `test_logging.py`
  - _Requirements: 1.5, 2.1–2.6, 3.2, 3.5, 5.4, 5.5, 6.1, 6.4, 9.1–9.5, 9.8_

- [x] 5. Loader
  - [x] 5.1 `ehr/loader.py`
  - [x] 5.2 `scripts/load_ehr.py`
  - [x] 5.3 `test_loader.py`, plus `scripts/tests/test_pack_with_module_08.py` (the real pack's 20 patients: persona gives multiple matches, then matches with postal code, and is eligible for a refill)
  - _Requirements: 4.1–4.5_

- [x] 6. Infrastructure
  - [x] 6.1 `versions.tf` (providers pinned: aws 6.70.0, genesyscloud 1.87.1, archive 2.8.1; lock file for macOS and Linux), `variables.tf`, `main.tf`
  - [x] 6.2 `kms.tf`, `dynamodb.tf`, `lambda.tf`, `iam.tf`
  - [x] 6.3 `genesys.tf`
  - [x] 6.4 `ssm.tf`, `outputs.tf`, `terraform.tfvars.example`
  - [x] 6.5 `terraform validate`; Checkov 116 passed, 0 failed, 19 documented skips; generated tfvars type-checked with `terraform console`
  - _Requirements: 3.1, 3.3, 5.1–5.3, 5.6, 6.2, 6.3, 7.1, 7.2_

- [x] 7. Module packaging
  - [x] 7.1 `module.yaml`, `pytest.ini`, `tests/requirements.txt`; helpers vendored
  - [x] 7.2 README and `architecture.mmd` (Mermaid; a PNG export for Builders Hub is still to do)
  - [x] 7.3 `check_all.py` and copy-out pass
  - _Requirements: 7.4, 8.1–8.4_

- [ ] 8. Sandbox (the maintainers' sandbox org and account)
  - [x] 8.1 `tests/sandbox/test_step1.py` (opt-in): step 1 outcomes and p95 latency through the Genesys data action execute API
  - [x] 8.2 Deployed to the sandbox (25 resources, us-west-2 and Genesys usw2), loaded 20 patients, 5/5 sandbox tests pass, p95 344 ms (E12), `log_scan.py` clean (E14)
  - [x] 8.3 All four "to verify in the sandbox" items resolved (see design)
  - [x] 8.4 Destroyed (25 resources). `teardown_scan.py` passes (E15); the KMS key is in PendingDeletion (7 days). The Genesys org has no CareConnect integrations, actions or credentials left
  - _Requirements: 2.6, 3.4, 7.3; evals E5, E12, E14, E15_
