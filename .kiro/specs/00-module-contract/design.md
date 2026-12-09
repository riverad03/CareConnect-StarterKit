# Design: 00-module-contract (Slice 2)

Implements `requirements.md` in this folder.

## Overview

Mostly documentation and checks, plus a small refactor. The contract goes in `modules/README.md`. Every rule that can be checked gets a check in `check_all.py`. The four Slice 1 modules change only where they deviate from the contract, and their behavior doesn't change.

| Area | Change |
|---|---|
| Contract | New `modules/README.md`; `structure.md` steering points to it |
| Layout | New `scripts/check_layout.py` (required items, allowed folders) |
| Manifest | Schema: `outputs`, and `optional` on `depends_on`; new cross-check against Terraform in `check_manifests.py` |
| README | Template update; `check_readmes.py` adds banner and diagram checks |
| Shared code | New helper `contracts` (the validator); `genesys` vendored into 08 and 12; region-map consistency test |
| Tests | `check_all.py` and `copy_out.py` scrub `CARECONNECT_*` |
| Diagrams | `scripts/render_diagrams.py` (mermaid-cli, pinned); README embeds must match `architecture.mmd` |

## Component 1: `modules/README.md` (the contract)

Sections, each rule followed by the check that enforces it, in brackets:

1. **Layout:** required `README.md`, `module.yaml`, `architecture.mmd`, `infra/`, `tests/` (with `requirements.txt`) [`check_layout`]. Conditional: `src/` for code, `lib/` when `helpers` is non-empty, `schemas/` when the module defines payloads [`check_layout`, `check_contracts`]. Optional: `flows/` (Architect templates), `web/` (local pages), `policy/` (policy documents), `pytest.ini`, `architecture.png` (rendered) [`check_layout`].
2. **Manifest:** annotated example of a complete `module.yaml` [`check_manifests`].
3. **Naming and tags:** `careconnect-<dep>-NN-<thing>` for AWS names; "<Name> (<dep>)" for Genesys objects; default tags `project`, `careconnect:module`, `careconnect:deployment` set in the provider block [`governance_scan`, `teardown_scan`].
4. **Parameters and scenario inputs:** manifest `parameters` and `scenario_inputs`; `params.py to-tfvars` writes `careconnect.auto.tfvars.json`; modules never read `journey/` directly [`check_isolation`, E3].
5. **Cross-module outputs:** publish with `aws_ssm_parameter` from a `local.published` map in `ssm.tf`, under `/careconnect/<dep>/<module>/<key>`, each also a Terraform output. Read with `aws_ssm_parameters_by_path` and `nonsensitive()`, through a `<name>_path` local, with an override variable for copy-out use. Declare reads in `depends_on` (`optional: true` when there's a fallback) [`check_manifests`].
6. **Shared helpers:** when code belongs in `shared/`; vendoring with `sync_helpers.py`; never edit `lib/` [`sync_helpers --check`, `check_isolation`].
7. **Payloads:** one JSON Schema per payload, examples including a negative one, the portable keyword subset [`check_contracts`, `contracts` unit tests].
8. **Tests:** tiers (unit/contract; sandbox; browser), markers and env vars, the docstring convention, no patient values printed, copy-out [`check_all`, `copy_out`].
9. **Logging:** the `logs` helper allowlist; exceptions by type only [E14 `log_scan`].
10. **Security:** least-privilege role per function, no wildcard actions, own CMK for stored data, Secrets Manager for secrets [Checkov, `governance_scan`, `check_hardcoded`, `check_secrets`].
11. **Teardown and cost:** destroy order follows `depends_on` in reverse; E15 scan per module; README Cost section states idle cost [`teardown_scan`, review].
12. **Demo-only shortcuts:** listed in README "Capability status" and in `checkov:skip` reasons beginning with "Demo-only" [review].

## Component 2: `scripts/check_layout.py`

For each module: fail on a missing required item; on `lib/` without helpers (or the reverse); on a top-level entry not in the allowed set (generated, git-ignored entries such as `.pytest_cache` and `__pycache__` are ignored). Added to `check_all.py` as "Module layout [E2]".

## Component 3: Manifest

Schema additions:

```yaml
depends_on:
  - module: 12-governance
    outputs: [data_protection_policy]
    optional: true        # new: the module has a fallback when it's absent
outputs: [integration_id, data_action_ids, ...]   # new: keys this module publishes to SSM
```

`check_manifests.py` gains a Terraform cross-check (regex-based, Terraform files are simple enough and the patterns are prescribed by the contract):

- **Published:** keys of `local.published` in `infra/ssm.tf` must equal `outputs`.
- **Read:** for each `<name>_path = "/careconnect/${var.deployment_name}/<NN-module>"` local, every `"${local.<name>_path}/<key>"` reference, plus literal `"/careconnect/${var.deployment_name}/<NN-module>/<key>"` strings, must be listed under that module in `depends_on`, and must be in that module's `outputs`.

Finding this surfaces today: module 08 reads 12's `data_protection_policy` (with a fallback) but declares no dependency. Fix: declare it with `optional: true`, and switch 08's literal path to the `<name>_path` local pattern.

## Component 4: README

- Template (`scripts/templates/module-README.md`): add the two Deploy sub-headings and the "Automated version" line in Try it; note that extra sections go after the 12 required ones.
- `check_readmes.py` already allows extra sections. Additions: the banner line must be present (match on "Demo only" and "not HIPAA compliant as delivered"); the README must contain exactly one Mermaid block identical to `architecture.mmd` (whitespace-trimmed).
- Today, 01, 08 and 12 have README diagrams that differ from their `.mmd` files. Fix: make the `.mmd` the source and paste it into the README (the README diagrams were edited later and are the more accurate ones; verify each by reading).

## Component 5: Shared code

- `shared/python/careconnect_lib/contracts.py`: the validator from `modules/08-ehr-data/src/ehr/validation.py` unchanged (`errors`, `validate`, `filter_to_schema`, `unsupported_keywords`, `InvalidInput`). Its tests move to `shared/python/tests/test_contracts.py`, including the check that it agrees with `jsonschema` on examples (the tooling venv has `jsonschema`).
- Modules 08 and 02: add `contracts` to `helpers`, delete their `validation.py`, change imports to `from careconnect_lib.contracts import ...`. 08's `test_validation_and_contracts.py` keeps its module-level agreement test against 08's own examples.
- `genesys` helper vendored into 12 (for `set_secret`, which drops its own `DOMAINS` and login code in favor of the helper's) and 08 (for the sandbox test's region map). The Lambda zips include `careconnect_lib/*.py`, so 08's zip gains `genesys.py`, which is unused at runtime. Acceptable: a few KB, and the alternative (a test-only vendoring path) adds a concept to the contract.
- `scripts/tests/test_region_maps.py`: parses the `regions = { ... }` block in `modules/01-front-door/infra/main.tf` and asserts its domains equal `genesys.DOMAINS`.

## Component 6: Test environment

`check_all.py` `cmd()` takes an `env` argument; `module_tests()` and `copy_out()` pass `os.environ` minus every `CARECONNECT_*` key. `copy_out.run_copy_out()` does the same. A test in `scripts/tests/` sets `CARECONNECT_SANDBOX=1` and asserts the scrubbed env lacks it.

## Component 7: Diagrams

- `scripts/render_diagrams.py [--module NN-name]`: runs `npx -y @mermaid-js/mermaid-cli@11.17.1 -i architecture.mmd -o architecture.png -b white` per module. Version 11.17.1 is the newest that supports the installed Node 18.20 (12.x needs Node 22.13+); pinned exactly. The output is git-ignored until the Developer Center publishing format is agreed (then the contract says whether PNGs are committed).
- Mermaid stays the source of truth; GitHub renders the README block.

## Component 8: Refactor and verification

1. Manifests: add `outputs` to all four; 08 adds the optional 12 dependency; 08 and 02 add `contracts`; 08 and 12 add `genesys`.
2. Code: 08 and 02 imports; 12 `set_secret` on the helper; 08 sandbox test on the helper; 08 `data-protection.tf` path local.
3. READMEs: diagram sync; template conformance.
4. `structure.md` steering: replace the contract table with a pointer to `modules/README.md` and the one-line summary.
5. Verification: `check_all.py` (now 14 checks) passes; then the sandbox run 12 → `set_secret` → 08 → load → 01 → 02, with each module's sandbox tests and the browser test, and teardown with E15. Module 02's real-wrap-up test needs a person for about two minutes, since the redeploy starts with an empty table.

## Decisions

| Topic | Choice | Why |
|---|---|---|
| Cross-check method | Regex over prescribed Terraform patterns | Small, readable, no HCL parser dependency; the contract fixes the patterns so the regex stays simple |
| Optional dependencies | `optional: true` on `depends_on` | Module 08's governance fallback is a real pattern worth naming |
| Vendoring `genesys` for a test | Accept the unused file in 08's zip | Keeps one vendoring rule |
| PNG diagrams | Rendered on demand, not committed yet | Publishing format still open; avoids binary drift in git |
