# Modules and the module contract

One folder per integration module, named `NN-<name>` (for example `08-ehr-data`). Every module teaches one Genesys Cloud ↔ AWS pattern, can be deployed and tested on its own, and keeps working after it's copied out of this repo.

This page is the **module contract**: the rules every module follows. It was written down in Slice 2 from what worked in modules 01, 02, 08 and 12. Each rule names the check that enforces it, in brackets; "[review]" means a person checks it. `uv run scripts/check_all.py` runs every automated check, and CI runs the same command.

| Module | Pattern | Journey step |
|---|---|---|
| [01-front-door](01-front-door/) | Digital bot flow with NLU, verification through data actions, context as participant data (`journey_step` 2 when it hands a verified patient to the AVA); minimal voice entry | 1 |
| [02-event-streaming](02-event-streaming/) | Genesys Cloud events in EventBridge, filtered and trimmed, processed exactly once into workitems | 7 |
| [03-agentic-self-service](03-agentic-self-service/) | A Genesys Cloud AVA (as code) renews and books through module 08's tools; the EHR enforces confirmation; handoffs carry a route and a note | 2, 3 |
| [04-multi-agent](04-multi-agent/) | The AVA delegates a check to an A2A agent on AgentCore Runtime through a data action and a bridge (the A2A client), sending only the minimum fields; rules decide, a governed model phrases. On by default (needs a named reviewer): an evidence investigation that searches synthetic documents and hands the evidence to a named reviewer | 3 |
| [05-orchestration](05-orchestration/) | A trigger and Architect workflow hand a queued conversation to Step Functions; rules set the triage level, a governed model writes the note, the result comes back as participant data and priority | 4 |
| [06-transcription-sentiment](06-transcription-sentiment/) | Genesys voice transcription events in AWS, enriched with Comprehend sentiment and Comprehend Medical entities | 5 |
| [07-agent-assist](07-agent-assist/) | Grounded next-step suggestions (Bedrock knowledge base on S3 Vectors) and a draft call summary, every model call governed | 5 |
| [08-ehr-data](08-ehr-data/) | EHR in AWS behind Web Services (or Lambda) data actions with JSON Schema contracts; for step 3, a coverage summary, true/false/unknown/conflicting coverage facts and recorded checks (direct invocation only) and benefits cases | 1, 2, 3 |
| [09-agent-app](09-agent-app/) | React app in the Genesys Cloud workspace (Interaction Widget, PKCE sign-in), fed live over an API Gateway WebSocket | 5 |
| [10-proactive-engagement](10-proactive-engagement/) | Reminders scheduled with EventBridge Scheduler, delivered by Genesys Cloud agentless messaging or voice | 7 |
| [11-lakehouse-analytics](11-lakehouse-analytics/) | Genesys Cloud conversation facts land hourly in an S3 data lake (minimum fields; details jobs for older data, the details query for recent data), queried with Athena; a reviewed checklist turns findings into AVA changes | 8 |
| [12-governance](12-governance/) | Encryption, secrets, data protection on logs, PHI guardrail (and an evidence guardrail for document-reading calls), AI audit, audit baseline | 6 |

Optional connectors live in [`connectors/`](../connectors/README.md): ServiceNow (benefits cases) and external FHIR (module 08 on a FHIR R4 server). The dependency map and the deploy and teardown order for the whole journey are in the [root README](../README.md#how-the-modules-depend-on-each-other); the step-by-step procedure is in [RUNBOOK.md](../RUNBOOK.md).

## 1. Layout

```
NN-name/
├── README.md            required. Blueprint-format README (section 4)
├── module.yaml          required. Manifest (section 2)
├── architecture.mmd     required. Mermaid source of the diagram, numbered flows
├── infra/               required. One Terraform root for the Genesys and AWS sides
├── tests/               required. With requirements.txt (pinned test dependencies)
├── src/                 when the module has code
├── lib/                 when module.yaml lists helpers. Generated; never edit
├── schemas/             when the module defines payloads (section 7)
├── flows/               optional. Architect flow templates
├── web/                 optional. Local test pages
├── policy/              optional. Policy documents
├── pytest.ini           optional. Usually `pythonpath = src lib`
└── architecture.png     optional. Rendered from architecture.mmd; git-ignored for now
```

- Required items exist; `lib/` exists exactly when `helpers` is non-empty; nothing else sits at the top level [`check_layout`].
- A new optional folder needs a change to this page and to `scripts/check_layout.py` [review].
- `architecture.mmd` is the source of truth. The README embeds the same Mermaid text (without `%%` comment lines) [`check_readmes`]. `uv run scripts/render_diagrams.py` renders `architecture.png` with a pinned mermaid-cli [review].

## 2. Manifest (`module.yaml`)

An annotated example, based on module 02 (see each module's own `module.yaml` for the real values):

```yaml
id: "02"                        # two digits; folder name is <id>-<name>
name: event-streaming
title: Event streaming & automation
steps: [7]                      # journey steps served (1-8)
slice: 1                        # slice the module first shipped in
depends_on:                     # deployed outputs read from other modules (never code)
  - module: 12-governance
    outputs: [genesys_secret_arn, kms_key_arn, data_protection_policy]
  - module: 01-front-door
    outputs: [wrapup_code_ids]
    # optional: true            # add when the module works without it (it has a fallback);
                                # 08-ehr-data uses this for 12's data protection policy
outputs: [followup_bus_name, workbin_id]   # keys this module publishes to SSM
genesys_features: [oauth_client, eventbridge_integration]
aws_services: [eventbridge, lambda, dynamodb]
adapters: {}                    # non-GA capability flags -> active path (GA path in v1)
connectors: []                  # optional third-party connectors (off by default)
helpers: [config, logs, genesys]          # vendored from shared/
parameters: [deployment.name, aws.region, aws.account_id, genesys.org_id]
scenario_inputs:                # Terraform variable -> scenario pack value
  follow_up: steps/7-follow-up.yaml#wrap_up_codes
ai_entry_points:                # only modules where text reaches a model (see section 10)
  - id: suggest_next_action
    kind: lambda                # or governed_helper (module 12's harness entry point)
    function_output: suggest_function_name
    purpose: agent_assist_suggestion
participant_data:               # careconnect.* keys this module reads and writes (section 13)
  reads: [careconnect.intent, careconnect.verified]
try:                            # how to try the module on its own
  driver: followup.try_it       # python -m target under src/ (src/followup/try_it.py)
  also_deploy: []               # modules beyond the transitive required dependencies (03: [01-front-door])
  dependency_params: {}         # parameters a module in the try set needs, for example
                                # {06-transcription-sentiment: {transcription.genesys_events: false}} (07)
  dependency_outputs: {}        # for a module in the try set that is already deployed: the outputs it must have
                                # published, for example {08-ehr-data: {write_operations_enabled: "true"}} (03)
  # journey_only: true          # module 10: no driver; also_deploy lists its journey set
capability_status: ga           # or adapter
```

- The manifest matches `scripts/schemas/module.schema.json`; folder name, dependencies and helpers exist [`check_manifests`].
- `outputs` equals the keys `infra/ssm.tf` publishes; every other module's output read in `infra/` is declared under `depends_on` and published by that module [`check_manifests`].
- `participant_data` names only keys in `scripts/schemas/participant_data.schema.json` (section 13); every key a module reads is written by some module; and every `careconnect.<key>` string in `src/**/*.py`, `infra/*.tf` and `flows/*` (not `lib/` or tests) is declared under `reads` or `writes`. The EventBridge sources `careconnect.transcripts`, `careconnect.assist` and `careconnect.followup` aren't participant data [`check_manifests`].
- `try`, when present: the driver file `src/<driver as path>.py` exists, every `also_deploy` module exists, every `dependency_params` module is in the try set (the module, its required dependencies and `also_deploy`, transitively) and sets only parameters that module lists, every `dependency_outputs` module is in the try set, also has `dependency_params` (the settings to re-apply it with) and reads only outputs that module lists, and a `journey_only` module names no driver [`check_manifests`]. `scripts/try.py` stops on a missing `dependency_params` setting for a module it will apply, and on a `dependency_outputs` value that differs for a module already deployed. Once every module has one, the block is required, and so is a driver unless `journey_only` is true.

## 3. Naming and tags

- AWS resource names: `careconnect-<deployment>-NN-<thing>` (for example `careconnect-demo-02-followup`). Log groups: `/aws/lambda/careconnect-<deployment>-NN-*` [`teardown_scan`].
- Genesys Cloud object names: "<Name> (<deployment>)", for example "CareConnect Nurse Line (demo)", so they never collide with existing objects and teardown removes only what the module made [review].
- Every AWS resource carries `project=careconnect`, `careconnect:module=<NN-name>` and `careconnect:deployment=<deployment>`, set once in the provider's `default_tags` [`governance_scan`, `teardown_scan`].

## 4. README

- The 13 sections of `scripts/templates/module-README.md`, in order: What this demonstrates · Where it fits in the journey · Architecture · Prerequisites · Deploy · Try it · Try it on its own · Adapt it to your use case · Teardown · Cost · Capability status · Optional connectors · Related Genesys blueprints. Module-specific sections go after them [`check_readmes`]. Until every module has it, "Try it on its own" is checked only where it's present: it must come right after "Try it".
- "Try it on its own" gives the try set, the `scripts/try.py` command that deploys it, the driver command that sends sample input, what to expect, what is billable while it's deployed, the participant-data keys the module reads, and any exception where the Genesys Cloud channel is the lesson. Module 10 says it's journey-only and why [review].
- Two Explore lines in "What this demonstrates" [`check_readmes`, checked when present until every module has them]:
  - `**Where Genesys meets AWS:**` with a relative link to lines of a file in the module (`[...](infra/api.tf#L3-L12)`). The file exists, the lines are inside it, and they hold the code comment that marks the meeting point (it contains "meet", for example "This is where Genesys Cloud and AWS meet").
  - `**See it run:**` with a recording or a captured example (synthetic data only), or `_Recording to come: placeholder for the maintainers._`.
- The banner line under the title: demo only, synthetic data, not HIPAA compliant as delivered [`check_readmes`].
- Deploy shows "From the CareConnect repo" and "From a copy of this folder". Try it gives manual steps, then the automated test [review].
- The Architecture section marks the step where Genesys Cloud and AWS meet, and the same point is commented in code [review].
- Time to deploy from the README is measured by someone outside the build team (eval E1), and capability claims are checked by subject-matter experts (eval E19) [review].

## 5. Parameters, scenario inputs and Terraform

- One Terraform root per module in `infra/`, with exact provider pins and a committed `.terraform.lock.hcl`. State is local [`check_all` Terraform fmt/validate].
- In the repo, `uv run scripts/params.py to-tfvars params/<deployment>.yaml --module NN-name` writes `infra/careconnect.auto.tfvars.json` from the manifest's `parameters` and `scenario_inputs`. From a copy, `infra/terraform.tfvars.example` shows every value [`params.py validate`, review].
- Module code never reads `journey/` and contains no use-case wording; story values arrive as Terraform variables [`check_isolation`, E3].
- No account IDs, ARNs with account IDs, Regions, or Genesys org or object IDs in code or IaC. Read them from parameters or outputs. The `careconnect:allow-hardcoded` marker needs a written reason [`check_hardcoded`].
- A `terraform_data` precondition block fails the plan early with a clear message when a dependency or required value is missing [review].

## 6. Cross-module outputs

Publish in `infra/ssm.tf`:

```hcl
locals {
  published = {
    workbin_id = genesyscloud_task_management_workbin.followup.id
  }
}

resource "aws_ssm_parameter" "published" {
  for_each = local.published
  name     = "/careconnect/${var.deployment_name}/${local.module}/${each.key}"
  type     = "String"
  value    = each.value
}
```

Each published key is also a Terraform output. Read another module's outputs through a `<name>_path` local, unwrap the values (the data source marks them all sensitive; these are IDs and ARNs), and offer an override variable so a copied module can run without the other module:

```hcl
locals {
  frontdoor_path = "/careconnect/${var.deployment_name}/01-front-door"
  frontdoor      = zipmap(data.aws_ssm_parameters_by_path.frontdoor.names, nonsensitive(data.aws_ssm_parameters_by_path.frontdoor.values))
  wrapup_code_ids = var.wrapup_code_ids != null ? var.wrapup_code_ids : jsondecode(lookup(local.frontdoor, "${local.frontdoor_path}/wrapup_code_ids", "{}"))
}
```

SSM parameters hold IDs and names only, never secrets [`check_manifests`, Checkov].

- Every read of an `optional: true` dependency has a fallback: a `lookup(...)` default, or an override variable on the same line (`var.<x> != null ? var.<x> : ...`) [`check_manifests`].
- Every required dependency is named by a precondition's `error_message` in `infra/*.tf` ("Deploy <NN-name> first ..., or set <variable>") [`check_manifests`].

## 7. Shared helpers and payload contracts

- `shared/python/careconnect_lib/` is the source of truth for code two or more modules use. Keep helpers small and readable: standard library plus boto3. A helper only one module uses belongs in that module [review].
- `uv run scripts/sync_helpers.py` copies the helpers a module lists into `lib/careconnect_lib/`. Never edit `lib/`; edit `shared/` and re-sync [`sync_helpers --check`].
- A module never imports code from outside its own folder [`check_isolation`, copy-out].
- Current helpers: `config` (settings from environment variables), `logs` (allowlisted JSON logging), `genesys` (Platform API client and region map), `contracts` (portable JSON Schema validator), `bedrock` (governed model calls; needs `config`, `logs`, `contracts`).
- Every payload a module sends or receives has `schemas/<name>.schema.json`, using the portable keyword subset in `contracts.SUPPORTED_KEYWORDS`, with at least one valid example and one negative example (`examples/<name>.invalid.<label>.json`) [`check_contracts`, `test_contracts_helper`].
- Modules validate inputs before acting and outputs before they leave, with `contracts.validate`, and drop undeclared fields with `contracts.filter_to_schema` [review, unit tests].

## 8. Tests

| Tier | Runs | How |
|---|---|---|
| Unit and contract | Always, no network: `check_all`, CI and copy-out | `pytest` from the module folder |
| Sandbox | Opt-in, against your Genesys org and AWS account | `@pytest.mark.sandbox`, skipped unless `CARECONNECT_SANDBOX=1` |
| Browser | Opt-in, sandbox tier | Playwright with installed Google Chrome (`channel="chrome"`) |

- `tests/requirements.txt` pins every test dependency; copy-out builds a fresh environment from it and runs the module's tests outside the repo (eval E2) [`copy_out`].
- `check_all` and copy-out run tests with every `CARECONNECT_*` variable removed, so a leftover sandbox setting can't change the result [`check_all`].
- Each sandbox test's docstring lists its environment variables and how to run it [review].
- Tests use synthetic data, build their own fixtures (they never read `journey/`), and never print patient values, including in assertion messages [review, E14].
- Each module's step tests cover the Section 5.2 outcomes for its journey step (eval E5) [review].

### Sample-input drivers (`src/<pkg>/try_it.py`)

Every module except 10 has a driver that sends synthetic input to its deployed resources, so it can be tried without the upstream modules. Run it from the module folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m <pkg>.try_it --deployment <deployment> --region <aws-region>
```

- Input comes from the module's own `schemas/examples` and synthetic fixtures in the module (made-up details, no use-case wording). A driver never reads `journey/` and never imports code from outside the module [`check_isolation`, copy-out].
- Resources come from the module's SSM outputs (`/careconnect/<deployment>/<module>/...`); deployment name and Region are arguments. A missing output exits 2 with "module NN isn't deployed for <deployment>" [unit tests].
- What it sends is validated against the module's schemas first. It goes through the entry point the live path uses (or the documented test entry), never the E10 red-team entry point and never `bedrock-runtime` directly [review].
- It prints IDs, outcomes and counts only: never patient fields, verification answers, transcript text or model text. Verification answers come from a file the user names (`--verify-file`) and are never printed [unit tests, E14].
- Its unit tests stub every AWS and Genesys call and cover the happy path, the refusal on missing outputs, and that nothing patient-like or sample-text-like is printed [`check_all`, copy-out].

## 9. Logging

- Log with the `logs` helper: allowlisted field names, simple values, exceptions by type only. Log IDs and outcomes, never patient fields or transcript text [E14 `log_scan`].
- Attach module 12's data protection policy to every log group, with the module's own copy as fallback [`governance_scan`].

## 10. Security

- One IAM role per function, no wildcard actions, resources scoped to the module's own resources [Checkov, `governance_scan`].
- A customer-managed KMS key per module for stored data (tables, queues, logs, Lambda environment) [`governance_scan`].
- Secrets in AWS Secrets Manager, read at runtime; never in parameters, code, environment variables or Terraform outputs [`check_secrets`, `check_hardcoded`].
- Network-exposed endpoints say how they're authenticated in the README [review].

### Governed AI (modules that call a model)

- Every model call goes through the shared `bedrock` helper (`GovernedModel.converse`), which applies module 12's PHI guardrail to the whole input and output and writes one AI action record per call. Never call `bedrock-runtime` directly, and never use `guardContent` tags (they let the untagged input skip the guardrail) [review, E10].
- The function's role may invoke models only with module 12's guardrail. Read `guardrail_arn`, `guardrail_version`, `ai_audit_log_group_arn` and `ai_model_id` from module 12's outputs and grant exactly this [`governance_scan` rule `BEDROCK_GUARDRAIL_REQUIRED`]:

```hcl
statement {
  sid       = "InvokeModelOnlyWithThePhiGuardrail"
  actions   = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]   # Converse uses these
  resources = [local.inference_profile_arn, local.foundation_model_arns...]
  condition {
    test     = "StringEquals"
    variable = "bedrock:GuardrailIdentifier"
    values   = ["${local.guardrail_arn}:${local.guardrail_version}"]
  }
}
statement {
  sid       = "ApplyThePhiGuardrail"
  actions   = ["bedrock:ApplyGuardrail"]
  resources = [local.guardrail_arn]
}
statement {
  sid       = "WriteAiActionRecords"
  actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
  resources = ["${local.ai_audit_log_group_arn}:*"]
}
```

- Patient-facing calls always use the PHI guardrail. A call that reads clinical documents and writes nothing a patient sees may use module 12's evidence guardrail instead (`evidence_guardrail_arn`, `evidence_guardrail_version`), in the same statements with that guardrail's ARN. Today only module 04's optional evidence investigation does. Every other call keeps the PHI guardrail, and the evidence guardrail only leaves out the topics the scenario names in `governed_ai.evidence_excluded_topics` [review, E10].
- One exception: a Bedrock knowledge base service role may invoke an embedding model without the guardrail condition, in a statement with Sid `KnowledgeBaseEmbeddings` that grants only `bedrock:InvokeModel` on embedding foundation models. Embedding models return vectors, not text, and guardrails don't apply to them. Index only non-patient content (for example procedure documents) [`governance_scan`].
- Retrieval (`bedrock:Retrieve`) embeds the query and returns stored passages without generating text, so it doesn't go through the guardrail. Generation from the retrieved passages always does [review].
- Set the helper's settings as environment variables: `CARECONNECT_AI_MODEL_ID`, `CARECONNECT_GUARDRAIL_ID`, `CARECONNECT_GUARDRAIL_VERSION`, `CARECONNECT_AI_AUDIT_LOG_GROUP`, `CARECONNECT_MODULE`, `CARECONNECT_DEPLOYMENT` [review].
- Label AI output with module 12's `ai_label` wherever a person sees it, and never present it as a diagnosis [review].
- Register every place where text reaches a model under `ai_entry_points` in `module.yaml`; a Lambda entry point takes `ai_entry_point.request` and returns `ai_entry_point.response` (module 12's schemas, copied into the module). `scripts/release/e10_redteam.py` must pass at 100% for each [E10].
- Leave Bedrock model invocation logging off: it stores full prompts and responses [review, E14].

## 11. Teardown and cost

- `terraform -chdir=infra destroy` removes everything the module created. Tear down in the reverse order of `depends_on` [`teardown_scan`, E15].
- The README Teardown section names anything to clean up first (for example, demo workitems) [review].
- The README Cost section states idle cost and names each fixed-cost item [review, E16].
- Stand-ins (the small resources a module creates when an optional upstream module is absent, for example its own wrap-up codes or queue) are named like everything else (`careconnect-<deployment>-NN-<thing>`, "<Name> (<deployment>)"), tagged, and removed by the module's own destroy. The README says when they're created; with the upstream module present, none are [review, `teardown_scan`].
- What a driver leaves behind (rows, records, workitems) is named in Teardown: removed by destroy, or listed by the IDs the driver printed. A driver disconnects any callback it created that is still waiting [review].

## 12. Demo-only shortcuts

Shortcuts that are fine for a demo but not for production are listed under "Demo-only shortcuts" in the README's Capability status section, and `checkov:skip` reasons for them start with "Demo-only" [review].

## 13. Participant data

Modules pass context along a conversation as Genesys Cloud participant data, in keys that start with `careconnect.`. Values are IDs, codes and short labels; `careconnect.patient_ref` is an opaque reference, never a name or a date of birth. Every key is declared in `scripts/schemas/participant_data.schema.json`, and each module lists the keys it reads and writes under `participant_data` in `module.yaml`, checked against its `src/`, `infra/` and `flows/` (not `lib/` or tests) [`check_manifests`]. The file names in the table are [review].

| Key | Meaning and values | Written by | Read by |
|---|---|---|---|
| `careconnect.journey_step` | Marks a CareConnect conversation and the step it reached: `"1"` (front door), `"2"` (handed to the AVA) | 01 (`flows/inbound-message-flow.yaml.tftpl`, `flows/voice-inbound-flow.yaml.tftpl`) | 06 (`src/transcripts/handler.py`: only marked calls are analyzed), 11 (`src/ingest/mapping.py`) |
| `careconnect.channel` | Entry channel: `voice` (set by the voice flow only) | 01 (`flows/voice-inbound-flow.yaml.tftpl`) | none in module code (visible to people in Genesys Cloud) |
| `careconnect.intent` | The front door intent ID from the scenario pack (step 1 intents, or the red-flag intent) | 01 (both flows) | 02 (`src/followup/handler.py`), 05 (`src/triage/steps.py`), 11 (`src/ingest/mapping.py`) |
| `careconnect.verified` | Whether the patient passed verification: `"true"` or `"false"` | 01 (both flows) | 02 (`src/followup/handler.py`), 11 (`src/ingest/mapping.py`) |
| `careconnect.patient_ref` | Opaque patient reference from module 08's verification, set only on a match | 01 (both flows) | 05 (`src/triage/steps.py`), 10 (`src/reminders/planner.py`) |
| `careconnect.reason_code` | The scenario's reason code for the contact (for example the red-flag reason) | 01 (both flows) | 05 (`src/triage/steps.py`), 11 (`src/ingest/mapping.py`) |
| `careconnect.handoff_route` | Where the AVA hands off: a module 01 queue key from the scenario's `handoff_routes` | 03 (`src/handoff/handler.py`) | 01 (`flows/inbound-message-flow.yaml.tftpl` transfers there), 11 (`src/ingest/mapping.py`) |
| `careconnect.handoff_category` | Why the AVA handed off: one of the scenario's `handoff_categories` | 03 (`src/handoff/handler.py`) | 05 (`src/triage/steps.py`), 11 (`src/ingest/mapping.py`) |
| `careconnect.handoff_summary` | The AVA's short handoff note (no identifiers) | 03 (`src/handoff/handler.py`) | 05 (`src/triage/steps.py`: the note is part of the triage summary input) |
| `careconnect.triage_level` | Triage level ID from the scenario's `triage_levels` | 05 (`src/triage/steps.py`) | people (the nurse's workspace) |
| `careconnect.triage_level_label` | That level's label | 05 (`src/triage/steps.py`) | people |
| `careconnect.triage_reasons` | The matched rule labels, comma-separated, or the scenario's default reason | 05 (`src/triage/steps.py`) | people |
| `careconnect.triage_summary` | The governed, AI-labeled note for the nurse, or the scenario's "unavailable" text | 05 (`src/triage/steps.py`) | people |
| `careconnect.triage_status` | `ok` or `summary_unavailable` | 05 (`src/triage/steps.py`) | people |

`careconnect.transcripts`, `careconnect.assist` and `careconnect.followup` are EventBridge event sources (modules 06, 07 and 02), not participant data.
