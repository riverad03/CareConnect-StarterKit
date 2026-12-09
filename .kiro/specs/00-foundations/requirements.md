# Requirements: 00-foundations (Slice 1)

## Introduction

Cross-cutting groundwork for Slice 1 of CareConnect (`BUSINESS_INTENT.md` Section 6.3). It gives modules 08, 12, 01 and 02 what they need to be built, checked and published as standalone blueprints: a parameters file and schema, the first form of the module manifest and README template, shared-helper vendoring, the scenario pack v1 layout with synthetic data, and the automated CI checks behind the module gate (E2, E6, E13, E14, E15).

Slice 1 is GA-only and intentionally minimal. The module contract is written down properly in Slice 2 from what works here, so this spec builds the first working form, not the final one.

Already in place: repo layout, steering files, `scripts/check_hardcoded.py` and a save hook that runs it.

Out of scope: any module's own code or infrastructure (separate specs), HealthLake and external FHIR backends (Slice 2), Bedrock Guardrails (Slice 2), AI evals E7–E11 (later slices).

## Glossary

- **Parameters file:** a YAML file, one per deployment, holding every environment-specific value (AWS account and Region, Genesys org Region, adapter flags, EHR backend, channel choices, secret names).
- **Manifest:** `module.yaml` in each module folder.
- **Vendored helpers:** copies of `shared/` helpers in a module's `lib/`.
- **Scenario pack:** a folder under `journey/` holding all story-specific content.
- **Module gate:** the evals a module must pass before it is marked done (Section 7.4).

## Requirements

### Requirement 1: Parameters file and schema

**User story:** As a solution consultant, I want to retarget CareConnect to my own Genesys org and AWS account by editing one file, so that I never edit source code to deploy.

#### Acceptance criteria

1. THE SYSTEM SHALL provide a JSON Schema for the parameters file in `params/` and a commented `params/example.yaml` that validates against it.
2. THE parameters schema SHALL cover at least: deployment name, AWS Region, Genesys Cloud Region, EHR backend (default `dynamodb`), scenario pack name, one adapter flag per non-GA capability in Section 6.2 (all defaulting to the GA path), reminder channel, connector flags (all defaulting to off), and the names (not values) of secrets in AWS Secrets Manager.
3. WHEN a parameters file is validated, THE SYSTEM SHALL report every schema violation with its field path and exit non-zero if any exist.
4. IF a parameters file contains a value that looks like a secret, THEN validation SHALL fail and name the field without printing the value.
5. THE SYSTEM SHALL provide a way to turn a validated parameters file into Terraform variable input for a module, so modules never read the parameters file format directly.
6. WHERE an adapter flag is set to a non-GA path that is not built yet, validation SHALL fail with a message saying that path is not available in v1.

### Requirement 2: Module manifest (first form)

**User story:** As a builder, I want each module to declare what it needs in one place, so that I can tell at a glance whether it will run in my org and what else I must deploy.

#### Acceptance criteria

1. THE SYSTEM SHALL provide a JSON Schema for `module.yaml` covering: module ID and name, journey steps, deployed-output dependencies on other modules, required Genesys org features, AWS services, adapter flags and active path, optional connectors, and vendored helpers.
2. WHEN CI runs, THE SYSTEM SHALL validate every `modules/*/module.yaml` against the manifest schema and fail on any violation.
3. IF a manifest declares a dependency on a module that does not exist, THEN validation SHALL fail.

### Requirement 3: README template and section check

**User story:** As a builder, I want every module README to have the same sections in the same order, so that I can find deploy, teardown and cost information without reading code.

#### Acceptance criteria

1. THE SYSTEM SHALL provide a module README template with the sections in Section 6.5, in order.
2. WHEN CI runs, THE SYSTEM SHALL check that every module README contains all required sections in the required order, and report any that are missing or out of order.

### Requirement 4: Shared-helper vendoring

**User story:** As a builder, I want to copy one module folder into my project and have it work, so that I don't need the rest of the repo.

#### Acceptance criteria

1. THE SYSTEM SHALL provide a sync script that copies each helper listed in a module's manifest from `shared/` into that module's `lib/`, and removes helpers no longer listed.
2. Each vendored file SHALL carry a header saying it is generated from `shared/` and must not be edited by hand.
3. WHEN CI runs, THE SYSTEM SHALL fail if any module's `lib/` differs from what the sync script would produce.
4. WHEN CI runs, THE SYSTEM SHALL fail if any file under a module folder imports code from outside that folder (Python and TypeScript; relative paths that leave the folder, and imports of `shared`).
5. THE SYSTEM SHALL provide a copy-out check that copies a module folder to a temporary location outside the repo and runs its unit tests there (the automated part of E2).

### Requirement 5: Scenario pack v1 layout and synthetic data

**User story:** As a solution consultant, I want the story kept in one folder, so that I can change a use case without touching module code.

#### Acceptance criteria

1. THE SYSTEM SHALL define the scenario pack layout under `journey/careconnect-health/` with documented locations for: organization and persona, use cases per step, prompts, rules, knowledge base documents, synthetic FHIR data and the demo script.
2. THE scenario pack SHALL include a committed set of 20 synthetic FHIR R4 patients, including the demo persona and a second patient who shares the persona's name and date of birth but differs on a secondary verification factor (for the "multiple matches" path), so that builders don't need to run Synthea.
3. THE SYSTEM SHALL document how the committed data was generated with Synthea and how to regenerate it.
4. THE scenario pack SHALL contain no real patient data. Every record SHALL be marked synthetic.
5. THE scenario pack SHALL include the Slice 1 story content needed by steps 1 and 7: the intents the front door detects and the care-plan tasks and reminder schedule created at wrap-up.

### Requirement 6: Automated checks in CI

**User story:** As a reviewer, I want the module gate's automated evals to run on every change, so that a module can't be marked done while failing them.

#### Acceptance criteria

1. THE SYSTEM SHALL provide a GitHub Actions workflow that runs on every pull request and push to `main`.
2. THE workflow SHALL run: the hardcoded-value check (E13), secret scanning, an IaC policy scan of every module's Terraform including a check for wildcard IAM actions (E13), parameters and manifest validation, README section checks, helper-sync drift and module isolation checks (E2), every module's unit and contract tests, and JSON Schema validation of every example payload in each module's `schemas/` (E6).
3. THE SYSTEM SHALL provide a single local command that runs the same checks as CI.
4. IF any check fails, THEN the workflow SHALL fail and identify the check and file.
5. THE workflow SHALL NOT need AWS or Genesys credentials.

### Requirement 7: Release-tier check tools

**User story:** As a reviewer, I want scripted checks for the parts of the module gate that need a deployed sandbox, so that results are repeatable.

#### Acceptance criteria

1. THE SYSTEM SHALL provide a log scan (E14) that reads a module's CloudWatch log groups for a time window and reports any occurrence of patient fields or transcript text from the scenario pack's synthetic data, without printing the matched values.
2. THE SYSTEM SHALL provide a teardown scan (E15) that lists any remaining AWS resources tagged `project=careconnect` (optionally filtered by `careconnect:module`) and exits non-zero if any exist.
3. THE release-tier tools SHALL use read-only AWS permissions and document the minimum IAM permissions they need.

### Requirement 8: Contributor setup

**User story:** As a contributor, I want to know exactly which tools to install, so that the checks and deploys work the first time.

#### Acceptance criteria

1. THE root README SHALL list the required local tools with pinned minimum versions (Python, Terraform, Node.js for module 09 later, AWS CLI) and how to check each.
2. THE root README SHALL include the Genesys org prerequisites checklist for Slice 1 from Section 8.3 of `BUSINESS_INTENT.md`.
3. All repo tooling dependencies SHALL be pinned to exact versions.

## Decisions (resolved 27 Oct 2026)

1. **Python:** repo tooling and Lambda code target Python 3.12, managed with `uv`.
2. **Terraform:** 1.9 or later required (1.17.0 used for the reference build).
3. **IaC policy scanner:** Checkov, pinned.
4. **Synthetic data:** 20 committed patients (Requirement 5.2 minimum raised accordingly), with Synthea documented for anyone who wants more.
