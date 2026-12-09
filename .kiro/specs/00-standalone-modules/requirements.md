# Requirements: 00-standalone-modules

## Introduction

`BUSINESS_INTENT.md` Section 3.1 sets out four ways into the repository: **Explore**, **Try one pattern**, **Run the journey** and **Make it yours**. This spec builds what the doors need. The decisions are in [`decisions.md`](decisions.md) (BI 3.1 and D1 to D10, all final; D10 stays open by design). The per-module analysis, contract changes and migration order are in [`investigation.md`](investigation.md).

The work follows this order:

1. The accuracy fixes in `investigation.md` Section 6 ("Do regardless"), plus two open Slice 6 review findings (R1, R2).
2. Option A, the "Try one pattern" door, in the migration order of `investigation.md` Section 6.
3. The other Section 3.1 doors: the preflight check, demo mode, the agent entry point (`AGENTS.md`), the root README front page and the Explore pointer in each module README.

Exit criteria: `uv run scripts/check_all.py` passes every check, including the new or changed manifest, README and layout rules. Copy-out (E2) passes for every module. Every module except 10 has a try set and a driver whose unit tests pass. The preflight check, demo mode and `scripts/try.py` have tests. After the changed modules are re-applied, the `demo` and `labs` deployments pass their evals (Requirement 13). Each new driver is shown working against a live deployment, in the way the maintainers chose ([`tasks.md`](tasks.md), live section).

E8, E10, E13 and E14 have zero tolerance throughout.

## Glossary

- **Foundation:** modules 12 (governance) and 08 (EHR data), deployed once per deployment (D1).
- **Journey link:** a dependency on another module's outputs that exists only because of the journey: events, queues, wrap-up codes, transcript or assist data, participant data. A platform dependency (module 12's secret, guardrail and AI audit trail; module 08's data actions and functions) is not a journey link.
- **Try set:** the modules to deploy so that one module can be tried: the foundation, the module, and any documented exception.
- **Stand-in:** a small resource a module creates for itself when the upstream module that normally provides it is absent, for example its own queue or event bus (D4).
- **AWS-only mode:** a producer module running without its Genesys side, so a consumer can be tried without a Genesys channel (module 06, D4).
- **Driver:** a sample-input program inside a module's `src/` (`src/<pkg>/try_it.py`) that sends the module synthetic input built from the module's own `schemas/examples` (D5).
- **Participant data:** the `careconnect.*` keys that CareConnect modules read and write on a Genesys Cloud conversation.
- **Door:** one of the four ways into the repository in Section 3.1.

## Requirements

### Requirement 1: Accuracy fixes ("Do regardless")

**User story:** As a builder, I want the manifests, the variables and the docs to say what the code does, so that I can trust them before I deploy anything.

#### Acceptance criteria

1. `modules/09-agent-app/module.yaml` SHALL mark its `12-governance` dependency `optional: true`, since every value 09 reads from 12 has a fallback and no precondition requires 12.
2. Modules 03, 05, 07, 09 and 11 SHALL offer the override variables in `modules/README.md` Section 6, following the pattern in `02-event-streaming/infra/main.tf`:
   - 03: the Genesys secret ARN and its key ARN, and module 08's data action IDs and names and whether writes are on.
   - 05: the Genesys secret ARN and its key ARN, and the nurse queue ID.
   - 07: module 06's transcript table name and ARN, its key ARN, and the insights bus name and ARN.
   - 09: the widget queue ID, and module 06's and module 07's table, key and bus outputs.
   - 11: the Genesys secret ARN and its key ARN.
3. WHEN an override variable is null, THE module SHALL read the value from SSM exactly as today, so that existing deployments plan no changes.
4. `scripts/check_manifests.py` SHALL fail WHEN a read of an `optional: true` dependency has no fallback (a `lookup` default, or a `var.<name> != null` override).
5. `scripts/check_manifests.py` SHALL fail WHEN a required (not optional) dependency has no `terraform_data` precondition whose `error_message` names that module's folder.
6. `scripts/check_manifests.py` SHALL detect cross-module reads in every pattern the modules use: the `<name>_path` local, the `local.outputs_of["NN-name"]` map and its aliases, and a path written directly in the data source.
7. `modules/README.md` SHALL document every `careconnect.*` participant-data key: its meaning, its values, the module that writes it and the modules that read it.
8. THE root README SHALL describe accurately which modules deploy alone and how. It SHALL NOT claim override variables that don't exist.
9. (R1) `journey/README.md`, `journey/careconnect-labs/README.md` and the root README SHALL say that the two packs differ in steps 1, 2 and 6. The labs README's difference table SHALL include `steps/6-governed-ai.yaml`.
10. (R2) `scripts/release/reset_eval_records.py` and the harness self-cleanup SHALL refuse to delete anything WHEN module 08's read function reports an `EHR_BACKEND` other than `dynamodb`. They SHALL say why, and `scripts/release/README.md` and RUNBOOK Section 6.2 SHALL state the limit.

### Requirement 2: The foundation

**User story:** As a builder, I want to deploy a small foundation once, so that I can then try any module with only that module on top.

#### Acceptance criteria

1. THE foundation SHALL be modules 12 and 08 (D1). Their READMEs and the RUNBOOK SHALL describe them as "foundation, deploy once".
2. THE Genesys OAuth secret SHALL stay in module 12 (D2). EVERY module that reads it SHALL also accept `genesys_secret_arn` and `genesys_secret_kms_key_arn` override variables. No module SHALL create its own copy of the secret.
3. Modules 04, 05 and 07 SHALL keep module 12 as a required dependency for governed AI (D3): one guardrail, one AI audit trail, and the E10 harness, `governance_scan.py` and `ai_audit_report.py` unchanged.
4. Module 08's "From a copy" Deploy path (export `GENESYSCLOUD_*` directly) SHALL be its primary single-module path.

### Requirement 3: Participant-data contract (D6)

**User story:** As a builder copying one module, I want to know which conversation keys it expects and which it sets, so that I can supply them from my own flows.

#### Acceptance criteria

1. THE repository SHALL declare every `careconnect.*` participant-data key in one JSON Schema, `scripts/schemas/participant_data.schema.json`.
2. THE manifest schema SHALL accept `participant_data: {reads: [...], writes: [...]}`. EVERY module whose code, flows or Terraform names a `careconnect.*` participant-data key SHALL declare that key under `reads` or `writes`.
3. `check_manifests.py` SHALL fail WHEN a manifest names a key the schema doesn't declare, WHEN module code, flows or Terraform name a participant-data key the manifest doesn't declare, or WHEN a key is read but no module writes it.
4. EventBridge source names such as `careconnect.transcripts` SHALL NOT count as participant-data keys.

### Requirement 4: Optional journey links (D4, D7)

**User story:** As a learner, I want each module to deploy with only the foundation, so that I can try one pattern without building the whole journey.

#### Acceptance criteria

1. EVERY journey link SHALL be optional in the manifest (`optional: true`), with a stand-in, an override variable, or both. Dependencies on module 12 for governed AI (04, 05, 07) and on module 08 for EHR data stay required.
2. Module 06 SHALL have an AWS-only mode, controlled by a parameter that defaults to today's behavior. In AWS-only mode it SHALL create no Genesys integration, no partner event bus and no org transcription check, and it SHALL keep its table, insights bus and analyzer.
3. Module 07's try set SHALL be the foundation, module 06 in AWS-only mode, and module 07. Its dependency on 06 stays required.
4. Module 02 SHALL create its own wrap-up codes, from the `follow_up` scenario input, and a small queue they're assigned to, WHEN module 01's wrap-up codes are absent and `wrapup_code_ids` isn't set.
5. Module 05 SHALL create its own triage queue WHEN module 01's queue is absent and the nurse queue override isn't set.
6. Module 09 SHALL create its own widget queue WHEN module 01's queue is absent and the override isn't set. It SHALL create stand-in buses and tables (same names pattern and key shapes, encrypted with module 09's key, with TTL) WHEN module 06's or module 07's outputs are absent and not overridden.
7. Module 10 SHALL stay journey-only (D7). Its try set is the foundation plus 01, 02 and 10, and its README SHALL say so. No module SHALL accept a `patient_ref` in an event.
8. Module 03's try set SHALL be the foundation plus 01 and 03, because the AVA is reached through module 01's web messaging channel. Its README SHALL say that the channel is the lesson.
9. WHEN an upstream module is present (or its override is set), THE consumer SHALL use it and create no stand-in, so that the `demo` and `labs` deployments plan no stand-in resources.
10. EVERY stand-in SHALL be named `careconnect-<deployment>-NN-<thing>` (AWS) or "<Name> (<deployment>)" (Genesys), tagged like every other resource, and removed by the module's own `terraform destroy` (E15).

### Requirement 5: Sample-input drivers (D5, D8)

**User story:** As a learner, I want one command that sends synthetic input to the module I deployed, so that I can see it work without the upstream modules or a phone call.

#### Acceptance criteria

1. EVERY module except 10 SHALL have a driver at `src/<pkg>/try_it.py`, run from the module folder as `PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt python -m <pkg>.try_it --deployment <d> --region <aws-region>`.
2. A driver SHALL build its input from the module's own `schemas/examples` and synthetic fixtures in its own folder. It SHALL NOT read `journey/` or import code from outside the module.
3. A driver SHALL find the deployment's resources from SSM outputs (`/careconnect/<d>/<module>/...`) and SHALL take the deployment name and Region as arguments (E13).
4. A driver SHALL print IDs, outcomes and counts only. It SHALL NOT print or log patient fields, verification answers, transcript text or model text (E14).
5. A driver that needs verification answers SHALL read them from a local file the user names and SHALL NOT print them: `--verify-file` for 04 and 08 (without it, 08 sends the schema example and reports the outcome), and `--script` for 03 (the lines a patient types). In the repo, `scripts/try.py` MAY write these files from the scenario pack into the module's git-ignored `.build/` folder.
6. A driver SHALL validate what it sends against the module's schemas before it sends it.
7. A driver SHALL go through the same entry point the live path uses, or the module's documented test entry. It SHALL NOT use the E10 red-team entry point of module 04, and it SHALL NOT call `bedrock-runtime` directly.
8. (D8) Module 06's driver SHALL mark only its own new synthetic conversation IDs as CareConnect conversations (the `CONV#<id>` / `META` item). THE module SHALL have no flag that skips the CareConnect check.
9. A driver that creates something in Genesys Cloud (a callback for 02 and 09, workitems through 02) SHALL print its IDs. It SHALL disconnect any callback it created that is still waiting when it finishes, and the README's Teardown SHALL name anything left to clean up.
10. EVERY driver SHALL have unit tests with stubbed AWS and Genesys calls, run by `check_all` and copy-out, that cover the happy path, refusal on missing outputs, and that nothing patient-like is printed.

### Requirement 6: Manifest `try` block

**User story:** As a maintainer, I want the try set and the driver recorded in the manifest, so that tooling and checks can use them.

#### Acceptance criteria

1. THE manifest schema SHALL accept `try: {driver, also_deploy, dependency_params, journey_only}`.
2. WHEN `try` is present, `check_manifests.py` SHALL fail on a driver module that doesn't exist under `src/`, an `also_deploy` module that doesn't exist, a `dependency_params` key for a module that isn't in the try set, or a `journey_only` module that names a driver.
3. AFTER every module has a `try` block, `check_manifests.py` SHALL require one in every manifest, and SHALL require a driver unless `journey_only` is true.

### Requirement 7: `scripts/try.py`

**User story:** As a learner, I want one command that deploys the foundation and one module, so that I can start trying a pattern in under 30 minutes.

#### Acceptance criteria

1. `uv run scripts/try.py <NN-name> --params params/<d>.yaml` SHALL compute the try set: the transitive required dependencies, plus `also_deploy`, in the RUNBOOK's deploy order.
2. IT SHALL skip a module whose outputs are already published in SSM for the deployment, and say so.
3. IT SHALL ask before each apply and SHALL run nothing without a yes. `--plan` SHALL print the try set and the commands without running them.
4. IT SHALL stop with the exact setting to add WHEN `dependency_params` asks for a parameter value the parameters file doesn't have.
5. IT SHALL run each module's documented pre-apply and post-apply steps (module 04's agent build, module 09's app build, module 12's `set_secret`, module 08's loader), and finally print the driver command.
6. IT SHALL validate the parameters file first, and it SHALL never destroy anything.
7. IT SHALL have unit tests for the try-set computation, skipping deployed modules, the `dependency_params` stop and the printed commands.

### Requirement 8: README contract for the doors (D9, Explore)

**User story:** As a learner without accounts, I want each module README to show where Genesys meets AWS and what happens at runtime, so that I understand the pattern in minutes. As a builder, I want one place in each README that says how to try the module on its own.

#### Acceptance criteria

1. EVERY module README SHALL have a required section "Try it on its own" right after "Try it". It SHALL give the try set, the one command to deploy it (`scripts/try.py`), the one command to send sample input (the driver), what to expect, what is billable while it's deployed, the participant-data keys the module reads, and any exception where the Genesys channel is the lesson. Module 10's section SHALL say it is journey-only and why.
2. EVERY module README SHALL have, in "What this demonstrates", a line starting `**Where Genesys meets AWS:**` with a link to the file and lines in the module that mark the meeting point. The linked lines SHALL contain the code comment that marks it.
3. EVERY module README SHALL have, in "What this demonstrates", a line starting `**See it run:**` with a recording or a captured example (synthetic data only), or the placeholder `_Recording to come: placeholder for the maintainers._`.
4. THE Architecture section's numbered runtime steps SHALL match the diagram's numbers, as today.
5. `scripts/check_readmes.py` and `scripts/templates/module-README.md` SHALL include the new section and the two lines. The check SHALL fail on a missing line, a link to a missing file, or a line range past the end of the file or without the marker comment.

### Requirement 9: Preflight check

**User story:** As a solution consultant, I want one command that tells me before the first deploy what is missing, so that I don't find out halfway through.

#### Acceptance criteria

1. `uv run scripts/preflight.py --params params/<d>.yaml [--modules NN,...]` SHALL check the parameters file, the local tool versions (uv, Terraform ≥ 1.9, AWS CLI v2, and Node 22 WHEN module 09 is chosen), the AWS account (the caller matches `aws.account_id` when set), Bedrock model access in the Region for `ai.model_id` (and the embedding model WHEN module 07 is chosen), the Genesys Cloud org features and licences the chosen modules need (`BUSINESS_INTENT.md` Section 8.3), and the OAuth client's roles against the permissions the chosen modules need.
2. IT SHALL make only read calls to Genesys Cloud (plus the OAuth token request) and to AWS. IT SHALL change nothing.
3. IT SHALL print one line per check (pass, fail or unknown, with what to do) and exit 1 WHEN any check fails. It SHALL never print a secret.
4. IT SHALL take Genesys credentials from `GENESYSCLOUD_*` in the environment, or from module 12's secret WHEN module 12 is already deployed.
5. IT SHALL have unit tests with stubbed AWS, CLI and Genesys responses.

### Requirement 10: Demo mode

**User story:** As a solution consultant who runs the same demo many times, I want one command that resets the deployment for the next demo.

#### Acceptance criteria

1. `uv run scripts/demo_mode.py --params params/<d>.yaml` SHALL (a) run the existing eval-record reset as a dry run and show the count, (b) list the test conversations waiting in the CareConnect queues, (c) show the demo agent's current presence, and (d) print the first step of the scenario pack's demo script.
2. WITH `--apply --expect-records N`, IT SHALL delete exactly the eval-created records through `reset_eval_records` (refusing on any other count), disconnect the waiting test conversations through `clear_queues`, and set the demo agent's presence (`--presence available`, the default, or `on_queue`).
3. IT SHALL never remove a loaded synthetic record. It SHALL touch Genesys Cloud only through read calls, except the queue cleanup and the presence change.
4. IT SHALL find the demo agent by `frontdoor.agent_email` from the parameters file, and SHALL print the user's ID, never the email.
5. IT SHALL have unit tests with stubbed AWS and Genesys calls.

### Requirement 11: Agent entry point

**User story:** As someone working through a coding agent, I want the agent to find the right door and stay inside the safety rules.

#### Acceptance criteria

1. THE repository SHALL contain `AGENTS.md` at the root. It SHALL name the four doors and the commands for each, and state the safety rules: synthetic data only, no secrets in files, ask before destroying or deleting anything, confirm the target account and org, keep the demo agent off queue during evals, and never log patient values.
2. `AGENTS.md` SHALL point to the RUNBOOK, the module contract and the Kiro steering files instead of repeating them.

### Requirement 12: Root README, RUNBOOK and dry-run material

**User story:** As any reader, I want the front page organized by what I want to do.

#### Acceptance criteria

1. THE root README SHALL be organized by the four doors. Each door SHALL state what it needs, how long it takes, what is billable while deployed and how to tear down, and SHALL carry the demo-only and not-HIPAA-compliant note.
2. THE RUNBOOK SHALL gain a "Try one module" section (foundation, `scripts/try.py`, driver, teardown), and SHALL run the preflight check before the first deploy and demo mode before each demo.
3. `journey/dry-runs/e1-timed-deploy.md` Run A SHALL use the try path for any module.
4. THE dependency map in the root README SHALL show the foundation and the optional journey links.

### Requirement 13: Verification

**User story:** As a maintainer, I want proof that nothing that worked before broke, and that the new doors work.

#### Acceptance criteria

1. `uv run scripts/check_all.py` SHALL pass every check (Node 22 on `PATH`, every `CARECONNECT_*` variable unset). Copy-out SHALL pass for every module.
2. AFTER the changed modules are re-applied, `demo` SHALL pass E7, E8, E10 (both suites), E11, E9, E14, the governance scan, and E5 steps 1, 3 and 8. `labs` SHALL pass E7, E8 and E10.
3. EACH re-apply on `demo` and `labs` SHALL plan no stand-in resources and no replacement of existing resources. Any plan that does SHALL be shown to a maintainer before it is applied.
4. EACH new driver SHALL be shown working against a live deployment, in the way the maintainers chose.
5. No AWS or Genesys resource SHALL be destroyed or deleted without a person's approval. Eval harnesses may delete only the EHR records their own cases created, through the reset with its count guard.

## Decisions

All final; see [`decisions.md`](decisions.md). Choices made in this spec where the decisions leave the detail open:

1. **Participant-data schema location:** one repo-level schema (`scripts/schemas/participant_data.schema.json`), next to the manifest schema, since it's checked by repo tooling. Each manifest's `participant_data` field travels with the module, so copy-out keeps the declaration.
2. **Module 09's journey links:** stand-ins in module 09 for module 06 and 07 outputs (the `investigation.md` recommendation for 09). Module 06's AWS-only mode serves module 07, where the real pipeline is the lesson.
3. **Module 06's mode switch:** a parameter (`transcription.genesys_events`, default `true`), not a CLI variable, so later applies keep the mode.
4. **Explore pointer placement:** two marked lines in "What this demonstrates", so the check can find them and they sit near the top.
5. **Demo agent presence default:** `available` (off queue), matching the rule for eval runs. The demo script says when to go On Queue.
