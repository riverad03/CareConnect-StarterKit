# Requirements: 00-module-contract (Slice 2)

## Introduction

Slice 2 first writes down the module contract from what worked in Slice 1, then refactors the four Slice 1 modules (01, 02, 08, 12) to match it (`BUSINESS_INTENT.md` Section 6.3, Slice 2 row). The contract is what lets a builder pick up any module and find the same shape, and what lets the remaining eight modules be built quickly and consistently.

This spec covers the cross-cutting work only. Module 12's guardrail and audit work and module 08's new backends have their own Slice 2 specs (`12-governance`, `08-ehr-data`), built after this one so they follow the written contract.

Exit criteria for this spec (from the Slice 2 row): Slice 1 modules still pass their gate; copy-out (E2) passes for every module; the contract is documented.

## What Slice 1 showed (inputs to the contract)

Surveyed across the four modules on 28 Oct 2026:

| Topic | What the modules do today | Contract target says |
|---|---|---|
| Diagram | Every module has `architecture.mmd` (Mermaid source), and the README embeds the same diagram | `architecture.png` |
| Folders | 01 has `flows/` and `web/` and no `src/`, `lib/` or `schemas/`; 12 has `policy/` | Fixed set: `infra/ src/ lib/ schemas/ tests/` |
| README | 12 required sections in order in all four; 08 adds "Rotating the API key" at the end | 12 sections in order |
| Duplicated code | `validation.py` is identical in 08 and 02. The Genesys region → domain map is in four places (shared `genesys.py`, 12's `set_secret.py`, 08's sandbox test, 01's `main.tf`) | Shared helpers are the single source |
| Cross-module outputs | SSM `/careconnect/<dep>/<module>/<key>`, overridable by a variable, read with `aws_ssm_parameters_by_path` (whose values must be unwrapped with `nonsensitive()`) | Not written down |
| Tests | Unit tests run by default; sandbox tests behind `CARECONNECT_SANDBOX=1` and the `sandbox` marker. A sandbox variable left in the shell made `check_all.py` run sandbox tests inside copied-out modules, which failed | Not written down |
| Demo-only shortcuts | Marked in README "Capability status" and in `checkov:skip` reasons | Not written down |

## Glossary

- **Module contract:** the written rules every `modules/NN-name/` folder follows (layout, manifest, README, outputs, tests, teardown).
- **Gate:** the evals a module must pass to be marked done (E2, E6, E13, E14, E15, its step tests in E5, E10 for AI entry points, E1/E19 for its README).

## Requirements

### Requirement 1: The contract is written down

**User story:** As a builder, I want one page that says how every CareConnect module is built, so that I can find my way around any module and build a new one the same way.

#### Acceptance criteria

1. THE repository SHALL contain the module contract in `modules/README.md`, so it's next to the modules and renders when someone browses the folder.
2. THE contract SHALL cover: folder layout (required and allowed optional folders), the manifest, README sections, naming and tagging, cross-module outputs (SSM paths and override variables), parameters and scenario inputs, shared helpers and vendoring, payload schemas, tests (unit, contract, sandbox, browser), logging, teardown, cost notes, and how demo-only shortcuts are marked.
3. EACH rule in the contract SHALL name the check that enforces it, or say that it's reviewed by hand.
4. THE steering file `structure.md` SHALL point to the contract instead of repeating it, so there's one source.

### Requirement 2: Folder layout matches what modules need

**User story:** As a builder, I want a fixed core layout with a short list of named optional folders, so that modules look alike without forcing empty folders.

#### Acceptance criteria

1. EVERY module SHALL have `README.md`, `module.yaml`, an architecture diagram, `infra/` and `tests/`.
2. A module SHALL have `src/` when it has code, `lib/` when it vendors helpers, and `schemas/` when it defines payloads. A module without code (like 01) SHALL NOT need empty folders.
3. THE contract SHALL list the allowed optional folders and their purpose: `flows/` (Architect flow templates), `web/` (local test pages), `policy/` (policy documents). Others SHALL need a contract change.
4. `check_manifests.py` (or a new layout check run by `check_all.py`) SHALL fail on a missing required item or an unlisted top-level folder.

### Requirement 3: Manifest

**User story:** As a builder, I want the manifest to describe the module completely, so that the tooling and a reader both know what it needs.

#### Acceptance criteria

1. THE manifest schema (`scripts/schemas/module.schema.json`) SHALL describe every field, and the contract SHALL show a complete annotated example.
2. THE manifest SHALL declare every SSM output another module reads under `depends_on`, and `check_manifests.py` SHALL fail when a module's Terraform reads `/careconnect/<dep>/<other-module>/<key>` without declaring it.
3. THE manifest SHALL list the module's own published outputs (new field `outputs`), and the check SHALL fail when `ssm.tf` publishes a key the manifest doesn't list, or the reverse.

### Requirement 4: README template

**User story:** As a builder, I want the README template to match what the published modules actually do, so that new modules start from a good example.

#### Acceptance criteria

1. `scripts/templates/module-README.md` SHALL keep the 12 required sections in order, and SHALL show, under Deploy, both "From the CareConnect repo" and "From a copy of this folder", and under Try it, the manual steps followed by the automated version.
2. Modules MAY add sections after the 12 required ones (for example 08's "Rotating the API key"). `check_readmes.py` SHALL allow that and still fail on missing or out-of-order required sections.
3. EVERY README SHALL keep the banner line (demo only, synthetic data, not HIPAA compliant as delivered).

### Requirement 5: Shared code has one source

**User story:** As a maintainer, I want logic that more than one module needs to live in `shared/`, so that a fix lands everywhere.

#### Acceptance criteria

1. THE portable schema validator SHALL move to `shared/python/careconnect_lib/contracts.py` and be vendored into 08 and 02. The module copies SHALL be removed and their imports updated.
2. THE Genesys region → domain map SHALL have one Python source (`genesys.DOMAINS`). Module 12's `set_secret` and module 08's sandbox test SHALL use the vendored helper.
3. Module 01's Terraform region map SHALL stay (Terraform can't import Python), with a comment pointing to `genesys.DOMAINS`, and a test SHALL fail if the two maps differ.
4. THE rule for when code belongs in `shared/` SHALL be in the contract: used by two or more modules, small, standard library plus boto3 only.

### Requirement 6: Tests are predictable

**User story:** As a reviewer, I want every module's tests to follow the same conventions, so that `check_all.py` and CI give the same answer on any machine.

#### Acceptance criteria

1. THE contract SHALL define test tiers: unit and contract tests (always run, no network), sandbox tests (`sandbox` marker, `CARECONNECT_SANDBOX=1`, real Genesys org and AWS account), and browser tests (sandbox tier, Playwright with installed Chrome).
2. `check_all.py` and `copy_out.py` SHALL run module tests with every `CARECONNECT_*` variable removed from the environment, so a leftover sandbox setting can't change the result.
3. EVERY sandbox test SHALL document its environment variables in its docstring, and SHALL print no patient values.

### Requirement 7: Diagrams

**User story:** As a builder, I want the diagram to be easy to keep accurate, and in the format the Developer Center needs.

#### Acceptance criteria

1. THE contract SHALL name the diagram format (see Open question 1).
2. THE diagram embedded in the README SHALL match the diagram file, and a check SHALL fail when they differ.

### Requirement 8: Slice 1 modules match the contract

**User story:** As a reviewer, I want the four published-ready modules refactored to the contract without changing what they do.

#### Acceptance criteria

1. Modules 01, 02, 08 and 12 SHALL pass every contract check.
2. Their unit, contract and copy-out tests SHALL pass with no change in behavior, and `check_all.py` SHALL pass all checks.
3. THE refactor SHALL be verified in the sandbox by deploying 12 → 08 → 01 → 02, running each module's sandbox tests and the module 01 browser test, and tearing down with E15 passing. The step 7 test can reuse an existing wrap-up (`CARECONNECT_USE_EXISTING=1`) or wait for a new one.

## Decisions (resolved 28 Oct 2026)

1. **Diagrams:** Mermaid (`architecture.mmd`) is the source of truth. A pinned `@mermaid-js/mermaid-cli` script renders `architecture.png` for publishing.
2. **Contract location:** `modules/README.md`.
3. **Manifest `outputs` field:** added; checked against `ssm.tf`.

Slice 2 decisions for the other specs, recorded here so they aren't lost:

4. **AI Control Plane:** no public API exists in the org's Platform API spec (only AVA's `/api/v2/agentic/virtualagents`; audit services include `GenesysCloudCopilot` and `AgentConfig`). Module 12 builds the Genesys-side AI audit with the GA Audit API. AI Control Plane setup is a documented manual step in module 12's README, labeled as UI-only. The capability table in `BUSINESS_INTENT.md` Section 6.2 is corrected. (Choice between "UI-only step" and "adapter" made by the agent: the Control Plane is GA, so the adapter pattern for non-GA capabilities doesn't fit; revisit if an API ships.)
5. **HealthLake:** OK to deploy briefly in the sandbox for testing (about $0.27 per hour per data store), torn down the same day. Opt-in, with a cost warning in module 08's README.
6. **External FHIR:** the public HAPI FHIR R4 server, synthetic data only, tagged as test data. SMART Health IT is the read-only fallback.
7. **Model:** Claude Haiku 4.5 (`us.anthropic.claude-haiku-4-5-20251001-v1:0`) by default, set in the parameters file.

## Open questions for review (answered above)

1. **Diagram format.** Every module has a Mermaid source (`architecture.mmd`) that GitHub renders in the README; none has the `architecture.png` the target layout names. I propose **Mermaid as the source of truth**, with a pinned `@mermaid-js/mermaid-cli` script that renders `architecture.png` for publishing, since the Developer Center blueprint format isn't agreed yet and their blueprints use images. Alternative: drop the PNG from the contract.
2. **Where the contract lives.** I propose `modules/README.md`. Alternatives: a `docs/` folder (not in the repo layout today), or a section of the root `README.md`.
3. **Manifest `outputs` field (Requirement 3.3).** New field; small change to all four manifests. OK?
