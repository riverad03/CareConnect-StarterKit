# Design: 00-foundations (Slice 1)

Implements `requirements.md` in this folder. Source of intent: `BUSINESS_INTENT.md` Sections 4, 6.1, 6.3 and 7.

## Overview

Foundations is repo tooling plus conventions. It ships no AWS or Genesys resources. Everything here exists so that each module can be:

1. **Deployed alone** with plain Terraform from its own folder (or from a copy of it).
2. **Deployed as part of the journey** from one parameters file.
3. **Checked automatically** for the CI part of its module gate.

The key design choice is that **the parameters tooling is a convenience layer, not a dependency**. A module's Terraform root takes ordinary Terraform variables with sensible defaults. The parameters file is turned into those variables by a script. A builder who copies one module never needs `scripts/` or `params/`.

```mermaid
flowchart LR
  P[params/my-demo.yaml] -->|validate| V[scripts/params.py]
  V -->|to-tfvars, filtered by manifest| T[modules/NN/infra/careconnect.auto.tfvars.json]
  T --> TF[terraform apply in modules/NN/infra]
  TF -->|publishes outputs| SSM[(SSM Parameter Store<br>/careconnect/&lt;deployment&gt;/&lt;module&gt;/...)]
  SSM -->|read by dependent modules| TF2[terraform apply in another module]
  B[Builder with a copied module] -->|writes terraform.tfvars by hand| TF
```

## Toolchain

| Tool | Version | Notes |
|---|---|---|
| Python | 3.12 | Managed with `uv`. Same major/minor as the Lambda runtime |
| uv | current | Creates `.venv` and installs pinned tooling from `pyproject.toml` / `uv.lock` |
| Terraform | ≥ 1.9 | Providers pinned per module (`hashicorp/aws`, `MyPureCloud/genesyscloud`) |
| Checkov | pinned | Terraform policy scan |
| detect-secrets | pinned | Secret scanning with a committed baseline |
| jsonschema, PyYAML, pytest, boto3, moto | pinned | Validation, tests and release-tier tools |

A root `pyproject.toml` (tooling only, not a package) pins every tool with `==`, and `uv.lock` is committed. `uv sync` recreates `.venv` with Python 3.12. The existing `.venv` (Python 3.9, only `faker`) is replaced.

## Component 1: Parameters (Requirement 1)

### Files

| Path | Purpose |
|---|---|
| `params/schema.json` | JSON Schema (draft 2020-12) for parameters files |
| `params/example.yaml` | Fully commented example; validates against the schema |
| `params/capabilities.yaml` | Which adapter paths are built. Mirrors Section 6.2; updated when a capability ships |
| `scripts/params.py` | `validate <file>` and `to-tfvars <file> --module <NN-name>` |

### Shape

```yaml
deployment:
  name: demo                     # lowercase, used in resource names and SSM paths
aws:
  region: us-east-1
  account_id: null               # optional guard: deploys fail if credentials point elsewhere
genesys:
  region: us-east-1              # Genesys Cloud region as used by CX as Code
  oauth_secret_name: careconnect/demo/genesys-oauth   # name in Secrets Manager, never the value
scenario:
  pack: careconnect-health
ehr:
  backend: dynamodb              # dynamodb | healthlake | external_fhir (only dynamodb built in Slice 1)
channels:
  reminder: web_messaging        # web_messaging | sms | voice
adapters:                        # each defaults to its GA path
  navigator: architect_inbound_flow
  orchestrator: architect_workflow
  ava_mcp: lambda_data_actions
  ava_a2a: data_action_bridge
connectors:
  servicenow: { enabled: false }
  external_fhir: { enabled: false }
```

### Rules

- **Secrets:** any key ending in `_secret_name` must look like a Secrets Manager name. Validation also runs the secret rules from `check_hardcoded.py` over every string value and fails on a match, naming the field path only.
- **Unbuilt paths:** the schema lists every path in Section 6.2 so the file shape doesn't change when a capability ships. A second pass checks each chosen value against `capabilities.yaml` and fails with "`adapters.navigator: navigator` is not available in v1" if it isn't built. The same applies to `ehr.backend` and connectors.
- **to-tfvars:** each module's manifest lists the parameters it consumes (`parameters:` key, dotted paths). `to-tfvars` writes only those, flattened to Terraform variable names (`aws.region` → `aws_region`), to `modules/NN/infra/careconnect.auto.tfvars.json`. That file is git-ignored. Modules never parse the parameters format.
- **Account guard:** when `aws.account_id` is set, each module's Terraform compares it to `aws_caller_identity` and fails the plan on mismatch. The value lives only in the user's git-ignored parameters file.

## Component 2: Module manifest (Requirement 2)

Schema at `scripts/schemas/module.schema.json`. Example:

```yaml
id: "08"
name: ehr-data
title: Backend / EHR data
steps: [1, 2]
slice: 1
depends_on: []                   # e.g. [{ module: 08-ehr-data, outputs: [ehr_function_name] }]
genesys_features: [data_actions]
aws_services: [lambda, dynamodb, kms]
adapters: {}                     # e.g. { navigator: architect_inbound_flow }
connectors: [external_fhir]
helpers: [config, logs]          # vendored from shared/python/
parameters: [deployment.name, aws.region, aws.account_id, ehr.backend]
capability_status: ga
```

Validation (in CI) checks the schema, that the folder name equals `<id>-<name>`, that every `depends_on.module` exists, and that every helper exists in `shared/`.

### Cross-module outputs

Modules depend on each other's **deployed outputs**, never code or Terraform state. A module publishes each output a dependent may need to SSM Parameter Store at `/careconnect/<deployment>/<NN-name>/<output>` (standard parameters, no cost). A dependent reads them with an `aws_ssm_parameter` data source. Each such input is also a Terraform variable; when the variable is set, SSM isn't read. That keeps a copied module deployable against any backend the builder already has.

### Terraform conventions (for module specs)

- Local state only (demo-only, documented). The README warns to keep the folder and its state until teardown.
- Resource names: `careconnect-<deployment>-<NN>-<purpose>`.
- Default tags via the AWS provider `default_tags`: `project=careconnect`, `careconnect:module=<NN-name>`, `careconnect:deployment=<name>`.
- Log groups are declared explicitly in Terraform (with tags, KMS key and retention) so teardown removes them. Lambda's auto-created log groups would be untagged and survive `destroy`.
- Genesys provider credentials come from environment variables (`GENESYSCLOUD_OAUTHCLIENT_ID`, `GENESYSCLOUD_OAUTHCLIENT_SECRET`, `GENESYSCLOUD_REGION`). A small wrapper, `scripts/genesys_env.sh`, exports them from Secrets Manager for the current shell without writing them to disk. Module READMEs show both that and the manual option.

## Component 3: README template and check (Requirement 3)

- Template: `scripts/templates/module-README.md`, with the 12 sections from Section 6.5 as `##` headings and a one-line prompt under each.
- Check: `scripts/check_readmes.py` parses `##` headings in every `modules/*/README.md` and reports missing or out-of-order sections. Extra sections are allowed between required ones.

The template lives under `scripts/` so CI never mistakes it for a module.

## Component 4: Shared-helper vendoring and isolation (Requirement 4)

### Layout

```
shared/python/careconnect_lib/<helper>.py      # source of truth
modules/NN-name/lib/careconnect_lib/<helper>.py # vendored copy
modules/NN-name/lib/careconnect_lib/__init__.py # generated
```

Module code imports `from careconnect_lib import logs`. The Lambda package is built from `src/` plus `lib/`, so the import works the same in tests, in a copied folder and in Lambda.

Foundations ships two helpers. Module specs add the ones they need (for example an EHR client in 08 and an idempotency helper in 02):

| Helper | Purpose |
|---|---|
| `config` | Read typed settings from environment variables set by Terraform; fail fast with the variable name when one is missing |
| `logs` | Structured JSON logging with an allowlist of safe fields (IDs, outcomes, durations, error codes). Unknown fields are dropped, and exception messages are replaced by the exception type, so patient data can't reach logs by accident (E14) |

### Scripts

- `scripts/sync_helpers.py [--check]` copies each manifest-listed helper into the module's `lib/` with a generated-file header (`# GENERATED from shared/python/... Do not edit; run scripts/sync_helpers.py`), removes unlisted ones, and writes `__init__.py`. With `--check` it compares only and exits non-zero on drift.
- `scripts/check_isolation.py` fails when a file under `modules/NN/` reaches outside the folder:
  - **Python:** parsed with `ast`. Fails on `import shared…`, `from shared…`, relative imports that resolve above the module root, and `sys.path` edits containing `..`.
  - **TypeScript/JavaScript:** import/require specifiers that start with `.` and resolve outside the folder.
  - **Terraform:** `module` blocks whose `source` is a local path outside the folder.
- `scripts/copy_out.py <NN-name>` copies the module folder to a temp directory, creates a fresh `uv` environment from the module's own `tests/requirements.txt`, and runs `pytest` there. It fails if tests import anything not present in the copy. The temp directory is removed with Python's `tempfile` cleanup.

## Component 5: Scenario pack v1 (Requirement 5)

```
journey/careconnect-health/
├── pack.yaml                  # name, version, description, synthetic: true
├── organization.yaml          # health system name, persona reference, queues used in the story
├── steps/
│   ├── 1-front-door.yaml      # verification factors, intents with sample utterances, route targets
│   └── 7-follow-up.yaml       # wrap-up → care-plan tasks, reminder offsets, message templates
├── prompts/README.md          # placeholder for later slices
├── rules/README.md            # placeholder (triage, payer rules)
├── knowledge-base/README.md   # placeholder (step 5)
├── demo-script.md             # Slice 1 portion: steps 1 and 7
└── data/
    ├── README.md              # generation and regeneration instructions
    ├── synthea.properties     # pinned generator settings
    └── fhir/<patient-id>.json # 20 trimmed FHIR R4 Bundles
```

### Synthetic data pipeline

1. Run a pinned Synthea release jar with a fixed seed (`-s` and `-cs`) for 20 living patients. Synthea needs Java 17 or later; the `data/README.md` documents that. It's only needed to regenerate.
2. `scripts/build_synthetic_data.py` post-processes the output:
   - Keeps only the resources Slice 1–2 need: Patient, Condition, MedicationRequest, AllergyIntolerance, Encounter (last few), Coverage.
   - Strips Synthea's numeric name suffixes for readable demo names.
   - Sets the demo persona's display values from `organization.yaml` (by patient ID, not in code).
   - Clones the persona's name and date of birth onto a second patient with a different postal code and phone, for the "multiple matches" path.
   - Adds `meta.tag` `HTEST` ("test health data", `http://terminology.hl7.org/CodeSystem/v3-ActReason`) to every resource.
3. The committed output is deterministic: re-running steps 1–2 with the same settings produces identical files, and a CI test checks that every resource carries the `HTEST` tag.

Loading data into an EHR backend belongs to the 08 spec.

## Component 6: CI (Requirement 6)

`scripts/check_all.py` is the single local entry point (`uv run scripts/check_all.py`). CI runs the same script, so local and CI results match.

| Check | Tool | Eval |
|---|---|---|
| Hardcoded values | `scripts/check_hardcoded.py` | E13 |
| Secrets | `detect-secrets scan` against `.secrets.baseline` | E13 |
| Terraform format and validate | `terraform fmt -check`, `terraform init -backend=false && terraform validate` per module | E13 |
| Terraform policy | Checkov over `modules/*/infra`, plus a custom Checkov policy that fails on any IAM `Action` containing `*` | E13 |
| Parameters | `scripts/params.py validate params/example.yaml` | E4 support |
| Manifests | `scripts/check_manifests.py` | E2 support |
| READMEs | `scripts/check_readmes.py` | E17 support |
| Helper drift | `scripts/sync_helpers.py --check` | E2 |
| Isolation | `scripts/check_isolation.py` | E2 |
| Contracts | `scripts/check_contracts.py`: every `schemas/*.schema.json` is a valid schema, and every `schemas/examples/<name>.*.json` validates against `<name>.schema.json` | E6 |
| Tests | `pytest` for `scripts/tests/` and each module's `tests/` | E2, E5 (unit) |
| Synthetic data | Tag and determinism tests | P4 |

`.github/workflows/ci.yml` runs on pull requests and pushes to `main` on `ubuntu-latest`. It installs uv, Python 3.12 and Terraform, and runs `check_all.py`. Third-party actions are pinned by commit SHA. No credentials or secrets are configured. Copy-out (`copy_out.py`) runs for each module in a matrix job.

## Component 7: Release-tier tools (Requirement 7)

| Script | Does | AWS permissions (read-only) |
|---|---|---|
| `scripts/release/log_scan.py --deployment <name> [--module NN-name] --since <minutes>` | Builds a list of sensitive tokens from the scenario pack's synthetic data (names, birth dates, phones, addresses, postal codes, medication and condition display text). Reads events from log groups prefixed `/aws/lambda/careconnect-<deployment>-` and `/careconnect/<deployment>/`. Reports log group, stream and token *type* per match, never the token | `logs:DescribeLogGroups`, `logs:FilterLogEvents` |
| `scripts/release/teardown_scan.py --deployment <name> [--module NN-name]` | Lists resources tagged `project=careconnect` (and the deployment or module tags) via the Resource Groups Tagging API, plus untagged leftovers it can find by name prefix (log groups, SSM parameters). Ignores KMS keys in `PendingDeletion`. Exits 1 if anything remains | `tag:GetResources`, `logs:DescribeLogGroups`, `ssm:DescribeParameters`, `kms:DescribeKey` |

Both use the default boto3 credential chain. The READMEs recommend a read-only profile, and a ready-made least-privilege IAM policy JSON ships in `scripts/release/iam-policy.json`.

Known limit: the Tagging API doesn't cover every resource type. The scan documents which types it checks; module specs add name-prefix checks for any untaggable resource they create.

## Component 8: Contributor setup (Requirement 8)

The root README gains a **Getting started** section:

- Tools and minimum versions: Python 3.12 (via uv), uv, Terraform 1.9, AWS CLI v2, Node.js 20 (only from module 09), Java 17 (only to regenerate synthetic data). Each has a version-check command.
- `uv sync` then `uv run scripts/check_all.py`.
- The Slice 1 Genesys org checklist from Section 8.3: OAuth client creation, integrations and data actions, Architect inbound flows, web messaging, the Amazon EventBridge integration.

## Error handling

- Every script exits 0 on success, 1 on findings, 2 on usage or environment errors (missing tool, unreadable file).
- Findings print as `path:line: rule` or `field.path: message`, one per line, so CI annotations and editors can link them.
- No script prints secret values or patient data. Tests assert this for the secret and log-scan paths.

## Testing strategy

- `scripts/tests/` holds pytest tests for every script, using fixture repos under `scripts/tests/fixtures/` (a good module, and bad modules for each isolation, drift, manifest and README failure).
- Parameters: a valid example, each schema violation type, an embedded secret, and an unbuilt adapter path.
- Release tools: tested with moto (mocked AWS). Real runs happen in the sandbox during module gates.
- Synthetic data: every resource tagged `HTEST`; the duplicate-match pair exists; regeneration is deterministic (tested on the post-processing step with a recorded Synthea output, so CI doesn't need Java).

## Decisions made in this design

| Decision | Choice | Why |
|---|---|---|
| Parameters → modules | Generated `*.auto.tfvars.json`, filtered by manifest | Modules stay plain Terraform and copyable |
| Cross-module outputs | SSM Parameter Store, overridable by variables | No shared state or code; free; retargetable |
| Terraform state | Local only | Fewest prerequisites for a jumpstart; one clear path |
| Secret scanning | detect-secrets (Python, pinned) | Same toolchain as everything else; no CI license needed |
| Helper package name | `careconnect_lib` | Avoids clashing with standard library names |
| Data tag | FHIR `meta.tag` `HTEST` | Standard code for test health data |

## Review decisions (27 Oct 2026)

1. **Cross-module outputs:** SSM Parameter Store, overridable by Terraform variables. Approved.
2. **Terraform state:** local only. No S3 backend example in v1. Module READMEs warn: "Keep this folder (and its `terraform.tfstate`) until you've run teardown." Release-tier runs (E5, E15, E16) run from the build machine that holds the state, not from CI.
