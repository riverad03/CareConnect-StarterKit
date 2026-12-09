# Tasks: 00-module-contract (Slice 2)

- [x] 1. Shared `contracts` helper (the validator), moved from module 08 with its history; tests in `shared/python/tests/test_contracts_helper.py` check it agrees with `jsonschema` on every module's examples. 08 and 02 vendor it; 02's copy is deleted. Finding: 02's schemas used `$schema`, outside the portable subset; removed.
- [x] 2. `genesys` helper vendored into 08 and 12. 12's `set_secret` and 08's sandbox test use `genesys.DOMAINS` (12's README and `pytest.ini` now use `src:lib`). `scripts/tests/test_region_maps.py` keeps 01's Terraform region map equal to it.
- [x] 3. Manifest schema: `outputs` (required) and `depends_on[].optional`. All four manifests list their outputs. 08 declares 12's `data_protection_policy` as an optional dependency and uses the `governance_path` local. 01 also declares `data_action_ids`, which it reads to republish flows.
- [x] 4. `check_manifests.py` cross-checks `outputs` against `infra/ssm.tf` and every cross-module read in `infra/` against `depends_on` and the other module's `outputs`; 6 new tests. All four modules pass.
- [x] 5. `check_layout.py` with 6 tests; added to `check_all.py`.
- [x] 6. `check_readmes.py`: banner and diagram checks, 4 new tests. 08's `architecture.mmd` updated to the web_services transport (it still showed the Lambda transport); 01, 08 and 12 READMEs now embed their `architecture.mmd`.
- [x] 7. `check_all.py` (`scrubbed_env`) and `copy_out.py` drop `CARECONNECT_*` for module and tooling tests; test added.
- [x] 8. `scripts/render_diagrams.py` (mermaid-cli 11.17.1, the newest for Node 18); rendered 02's diagram to confirm; PNGs git-ignored.
- [x] 9. Contract in `modules/README.md` (12 sections, each rule with its check); README template updated; `structure.md` steering points to the contract.
- [x] 10. `check_all.py` passes all 14 checks.
- [x] 11. Sandbox (28 Oct 2026), refactored code:
  - Deployed 12 (13 resources) → `set_secret` through the shared helper (login verified) → 08 (37) → loaded 20 patients → 01 (19) → 02 (26). 01 and 02 first refused to deploy when started before 08 had published its outputs: the preconditions worked as intended.
  - Sandbox tests pass: 12 masking (1), 08 data actions (5), 01 guest sessions (2), 01 Messenger browser test (1), 02 rule through `TestEventPattern` (1), 02 step 7 with a real wrap-up by a person (1): workitem created, `FollowUpPlanned` published, replay returned `duplicate`, DLQ empty.
  - `log_scan` (E14) clean over 3 hours; `governance_scan` passes on 53 resources.
  - Teardown 02 → 01 → 08 → 12, E15 pass for each and for the whole deployment (including the partner event source). Genesys org check: no CareConnect objects left.
