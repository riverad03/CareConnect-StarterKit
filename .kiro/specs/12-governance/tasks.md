# Tasks: 12-governance (Slice 1 baseline)

- [x] 1. Parameters: `governance` block (budget email, monthly budget, create_trail)
- [x] 2. Module code: `policy/data-protection-identifiers.json`, `governance/policy.py`, `governance/set_secret.py`, tests (14 pass)
- [x] 3. Infrastructure: KMS, secret (no version), secret policy, findings and canary log groups, data protection policy on canary, SSM outputs, opt-in trail, opt-in budget; validate, and Checkov passes 40 with 0 failures and 13 documented skips
- [x] 4. Module packaging: manifest, README, architecture, copy-out
- [x] 5. `scripts/release/governance_scan.py` with rule tests (26); read-only IAM policy updated
- [x] 6. Module 08: data protection policy on both log groups (SSM lookup with fallback); repo test that identifiers match
- [x] 7. Sandbox (27 Oct 2026, us-west-2):
  - The hand-made secret was replaced. Module 12 applied 13 resources.
  - `set_secret.py` verified the Genesys login and stored the value. `genesys_env.sh` reads it.
  - Module 08 redeployed (27 resources) with module 12's policy on both log groups. Its 5/5 sandbox tests pass, p95 421 ms.
  - Masking test passes: SSN and date of birth were masked in the stored event, and a findings report was delivered. The synthetic full name was not detected, a known limit of the Name identifier for some names.
  - `governance_scan.py`: 24 resources checked, 0 failures, trail coverage from the account trail.
  - `log_scan.py`: clean.
  - Fixes found here: the scan now ignores CloudWatch's delivery-check messages and canary findings, and summarizes findings by source log group and identifier. `set_secret.py` now reports a missing secret without a traceback.
- [x] 8. Teardown: module 08 (27 resources), then module 12 (13 resources). `teardown_scan.py` passes per module and for the whole `demo` deployment (E15). No CareConnect secrets or key aliases remain; KMS keys are in PendingDeletion
