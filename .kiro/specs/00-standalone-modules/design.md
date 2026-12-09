# Design: 00-standalone-modules

Implements `requirements.md` in this folder, following the decisions in `decisions.md` and the analysis in `investigation.md`.

## Overview

| Area | Change |
|---|---|
| Accuracy fixes | 09 manifest; override variables in 03, 05, 07, 09, 11; participant-data keys in `modules/README.md`; root README dependency text; R1 docs (packs differ in steps 1, 2 and 6); R2 reset refuses non-DynamoDB backends |
| Manifest checks | `check_manifests.py` reads every cross-module read pattern, and enforces optional-dependency fallbacks, required-dependency preconditions, participant data and the `try` block |
| Contract | `module.schema.json` gains `participant_data` and `try`; new `scripts/schemas/participant_data.schema.json`; `modules/README.md` Sections 2, 4, 6, 8, 11; README template and `check_readmes.py` gain "Try it on its own" and the Explore lines |
| Modules | Foundation framing (12, 08); journey links optional with stand-ins (02, 05, 09) or AWS-only mode (06); a driver in every module except 10 |
| Repo tooling | `scripts/try.py`, `scripts/preflight.py`, `scripts/demo_mode.py`, each with tests |
| Docs | `AGENTS.md`; root README by the four doors; RUNBOOK "Try one module", preflight and demo mode; E1 Run A |

Nothing here changes what a deployed module does when its upstream modules are present. The `demo` and `labs` deployments must plan no stand-ins and no replacements.

## Component 1: Accuracy fixes

### 1.1 Override variables (modules/README.md Section 6)

The same shape as `02-event-streaming/infra/main.tf`: a nullable variable, and the local takes it when it's set, otherwise the SSM value with its current default.

| Module | New variables (all `default = null`) | Locals they replace |
|---|---|---|
| 03 | `genesys_secret_arn`, `genesys_secret_kms_key_arn` (string); `ehr_data_actions` (object `{ids = map(string), names = map(string), write_operations_enabled = bool}`) | `credentials_arn`, `credentials_key_arn`, `ehr_action_ids`, `ehr_action_names`, `ehr_writes_enabled` |
| 05 | `genesys_secret_arn`, `genesys_secret_kms_key_arn`; `nurse_queue_id` (string) | `credentials_arn`, `credentials_key_arn`, `nurse_queue_id` |
| 07 | `transcripts` (object `{table_name, table_arn, kms_key_arn, bus_name, bus_arn}`, all strings) | `transcript_table_name`, `transcript_table_arn`, `transcript_kms_key_arn`, `insights_bus_name`, `insights_bus_arn` |
| 09 | `widget_queue_id` (string); `transcripts` (as in 07); `assist` (object `{table_name, table_arn, kms_key_arn, bus_name, bus_arn}`) | `widget_queue_id`, the five 06 locals, the five 07 locals |
| 11 | `genesys_secret_arn`, `genesys_secret_kms_key_arn` | `credentials_arn`, `credentials_key_arn` |

Each precondition message gains ", or set <variable>". Each module's `infra/terraform.tfvars.example` and README "Prerequisites > Other modules" list the new variables. Governed-AI values (guardrail, audit, model) get no override (D3).

### 1.2 Manifest and docs

- `09-agent-app/module.yaml`: `12-governance` gets `optional: true` with the comment "without module 12, the label defaults to AI-generated and the module's own data protection policy applies".
- `modules/README.md` gains a new Section 13, "Participant data", with one table row per key (meaning, values, writer, readers). The rows come from the code (`grep -rn "careconnect\.[a-z_]*"` in `src/`, `infra/`, `flows/`):

| Key | Written by | Read by |
|---|---|---|
| `careconnect.intent`, `careconnect.journey_step`, `careconnect.patient_ref`, `careconnect.verified`, `careconnect.reason_code`, `careconnect.channel` | 01 (flows) | 02 (intent, verified), 05 (intent, patient_ref, reason_code), 06 (journey_step), 10 (patient_ref), 11 (intent, verified, journey_step, reason_code) |
| `careconnect.handoff_route`, `careconnect.handoff_category`, `careconnect.handoff_summary` | 03 (`handoff/handler.py`) | 01 (route, `infra/self-service.tf`), 05 (category, summary), 11 (category, route) |
| `careconnect.triage_level`, `_level_label`, `_reasons`, `_summary`, `_status` | 05 (`triage/steps.py` publish) | people (the nurse's workspace) |

  The coder confirms each row against the code before writing it.
- Root README "How the modules depend on each other": replace the last paragraph with an accurate one. Every module deploys alone from a copy of its folder. Its README's Deploy section lists the override variables that replace other modules' outputs, and its "Try it on its own" section gives the try set. (The paragraph is rewritten again in Component 9 for the doors.)

### 1.3 R1: the packs differ in steps 1, 2 and 6

- `journey/careconnect-labs/README.md`: add a `steps/6-governed-ai.yaml` row ("The guardrail also masks lab values (a `LAB_VALUE` regex) and denies result interpretation (a `ResultInterpretation` denied topic)"; confirm the wording against the file). Change "Everything else is a copy ... steps 3 to 8" to "steps 3, 4, 5, 7 and 8".
- `journey/README.md` line 15 and root README line 54: "Steps 1 and 3 to 8 are the same" becomes "Steps 3, 4, 5, 7 and 8 are the same story in both packs; step 1 adds a `lab_results` intent and step 6 adds lab-value masking."

### 1.4 R2: the reset refuses on FHIR backends

`scripts/release/_records.py` gains `ehr_backend(session, deployment) -> str`, which reads `EHR_BACKEND` from the read function's environment, next to `ehr_table` (same `get_function_configuration` call; refactor both to share one helper `_read_function_env`). If the variable is missing, it reads module 08's SSM output `ehr_backend`. `reset_eval_records.main` refuses (exit 1, nothing deleted, prints "module 08 uses the <backend> backend; this reset only covers dynamodb, so FHIR records would stay") unless the backend is `dynamodb`, even on a dry run. `messaging_evals.py` self-cleanup calls the same check and skips the cleanup with a warning line. Tests are added in `scripts/tests/test_records.py`, and the limit is documented in `scripts/release/README.md` and RUNBOOK 6.2.

### 1.5 Pre-existing finding: secret scan baseline

At base `124ecf2`, `check_secrets.py` fails on 18 "Base64 High Entropy String" findings in `journey/careconnect-labs/data/fhir/*.json`. They are the same kind of Synthea content the baseline already accepts for `careconnect-health` (`is_secret: false`). The fix: confirm each finding is synthetic Synthea data (look at the JSON path of each line, never print the value), regenerate the baseline as `scripts/check_secrets.py` documents, and mark the new entries `is_secret: false`.

## Component 2: `check_manifests.py`

### 2.1 Read detection

`terraform_reads(infra)` returns `(module, key, line)` and recognizes:

1. `<name>_path = "/careconnect/${var.deployment_name}/<NN>"` with `"${local.<name>_path}/<key>"` (today).
2. Literal `"/careconnect/${var.deployment_name}/<NN>/<key>"` (today).
3. `local.outputs_of["<NN>"]` used as `lookup(local.outputs_of["<NN>"], "<key>", ...)` or `local.outputs_of["<NN>"]["<key>"]`, and an alias `<alias> = local.outputs_of["<NN>"]` used as `lookup(local.<alias>, "<key>", ...)` (03, 05, 09).
4. `data "aws_ssm_parameters_by_path" "<ds>" { path = "/careconnect/${var.deployment_name}/<NN>" }` with a local `<alias> = zipmap(... data.aws_ssm_parameters_by_path.<ds>.names ...)` used as `lookup(local.<alias>, "<key>", ...)` (11 today; 11 moves to pattern 1 with its override variables, but the checker keeps pattern 4 for copied modules).

Every read that's found and isn't declared is reported, as today. Turning on patterns 3 and 4 may surface undeclared reads in 03, 05, 09 and 11. Fix those manifests in the same item.

### 2.2 Optional fallbacks and required preconditions

- **Fallback:** for each read of an `optional: true` dependency, the line holding the read must be inside a `lookup(` with a third argument, or the local it sets must be guarded by `var.<x> != null ?` on the same line. Otherwise: "`<module>/<key>` comes from an optional dependency but has no fallback (a lookup default or an override variable)".
- **Precondition:** for each required dependency, some `error_message` string in `infra/*.tf` must contain the dependency's folder name. Otherwise: "`<module>` is required but no precondition names it (add a terraform_data precondition: 'Deploy <module> first ...')".

### 2.3 Participant data

- Schema: `scripts/schemas/participant_data.schema.json`, a JSON Schema object with one property per key (`type: string`, `description` naming meaning, values and writer), `additionalProperties: false`.
- Rules: every key in `participant_data.reads` and `.writes` is a property of that schema. Every read key is written by some module. Every `careconnect\.[a-z_]+` string in a module's `src/**/*.py`, `infra/*.tf` or `flows/*` (excluding `lib/` and tests) that isn't an EventBridge source is declared under `reads` or `writes`. The EventBridge sources are the values of `source` / `Source` in the module's code and Terraform; the checker keeps a small constant `EVENT_SOURCES = {"careconnect.transcripts", "careconnect.followup", "careconnect.assist"}` with a comment saying so, and a test checks that every `Source=` / `source = ` value found in the modules is in it.
- Manifests that gain the field: 01, 02, 03, 05, 06, 10 and 11, with the reads and writes in Component 1.2.

### 2.4 `try` block

```yaml
try:
  driver: assist.try_it                 # python -m target under src/ (src/assist/try_it.py)
  also_deploy: []                       # modules beyond the transitive required dependencies (03: [01-front-door])
  dependency_params:                    # parameters a dependency needs for this try set
    06-transcription-sentiment: {transcription.genesys_events: false}
  journey_only: false                   # true for module 10: no driver; also_deploy lists its journey set
```

Rules when present: `src/<driver as path>.py` exists; `also_deploy` modules exist; `dependency_params` modules are in the try set and the keys are parameters that module lists; `journey_only: true` has no `driver`. A `REQUIRE_TRY` constant (False until Component 10, then True) makes the block required in every manifest and the driver required unless `journey_only`.

## Component 3: Schemas

`scripts/schemas/module.schema.json`:

```json
"participant_data": {"type": "object", "additionalProperties": false,
  "properties": {"reads": {"type": "array", "items": {"type": "string", "pattern": "^careconnect\\.[a-z_]+$"}, "uniqueItems": true},
                 "writes": {"type": "array", "items": {"type": "string", "pattern": "^careconnect\\.[a-z_]+$"}, "uniqueItems": true}}},
"try": {"type": "object", "additionalProperties": false,
  "properties": {"driver": {"type": "string", "pattern": "^[a-z_]+(\\.[a-z_]+)+$"},
                 "also_deploy": {"type": "array", "items": {"type": "string", "pattern": "^[0-9]{2}-[a-z][a-z0-9-]*$"}, "uniqueItems": true},
                 "dependency_params": {"type": "object", "additionalProperties": {"type": "object"}},
                 "journey_only": {"type": "boolean"}}}
```

Neither field is in `required`. Component 10 makes `try` required through the checker, not the schema, so copied modules from older versions still validate.

`params/schema.json` gains `transcription: {genesys_events: boolean, default true}` (module 06 only, Component 4.4). `params/example.yaml` documents it.

## Component 4: Modules (migration order)

Each module item covers: the code or Terraform change, the driver with its unit tests, the manifest (`try`, `participant_data`, `optional`), and the README ("Try it on its own", "Where Genesys meets AWS", "See it run", Teardown and Cost notes for stand-ins and driver artifacts).

**Driver shape (all modules).** `src/<pkg>/try_it.py`:

```python
"""Try module NN on its own: <one line>. Synthetic input from schemas/examples only.
    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
        python -m <pkg>.try_it --deployment <d> --region <aws-region> [--genesys-region <r>] [...]
Prints IDs, outcomes and counts only."""
def outputs(session, deployment, module) -> dict          # SSM /careconnect/<d>/<module>/, values unwrapped
def build_input(...) -> dict                               # from schemas/examples, validated with contracts.validate
def run(args, session=None, out=print) -> int              # injectable session and printer for tests
def main(argv=None) -> int
```

A missing output gives exit 2 and "module NN isn't deployed for <d>: run scripts/try.py NN-name". Modules without the `contracts` helper (01) validate with the module's own schema check in its tests. Genesys calls in drivers use the vendored `genesys.GenesysClient` with module 12's secret (or `--genesys-secret-arn`), so no new helper is needed.

| Order | Module | Code / Terraform | Driver | Try set |
|---|---|---|---|---|
| 1 | 12 | README framing only; add the code comment marking the meeting point in `set_secret.py` (the Genesys login check) | `governance.try_it`: `DescribeSecret` on the Genesys secret (no value), then one governed call through `bedrock.GovernedModel.converse` with a synthetic in-module prompt containing a made-up phone number; prints guardrail outcome (`masked`/`blocked`/`none`) and the AI audit record ID | 12 |
| 1 | 08 | README: "From a copy" is the primary single-module path; foundation framing | `ehr.try_it`: invokes the read function with `verify_patient` (`--verify-file`, else `verify_patient.input.primary.json`), then `get_patient_context` on a match; prints statuses and counts | 08 (+12 optional) |
| 2 | 01 | Move `tests/sandbox/guest.py` to `src/frontdoor_tools/guest.py`; `pytest.ini` `pythonpath = src tests/sandbox`; sandbox tests import `frontdoor_tools.guest`; add `boto3==1.35.49` to `tests/requirements.txt`; mark the meeting point in `infra/flows.tf` or the data action call in `flows/bot-flow.yaml.tftpl` | `frontdoor_tools.try_it`: opens a web messaging guest session on `web_deployment_id`, sends `--text` (default "Hello"), reports the number of bot replies and whether quick replies arrived | F + 01 |
| 2 | 04 | none | `bridge.try_it`: `verify_patient` through 08 (`--verify-file`), then the bridge exactly as API Gateway calls it (the shared key read from 04's secret, as `e11_delegation.Sandbox.bridge` does), with `check_prior_authorization.input.ok.json` and the real `patient_ref`; prints status and determination | F + 04 |
| 3 | 11 | Override variables (1.1); move to the `governance_path` pattern | `ingest.try_it`: writes 3 synthetic rows built from `curated_conversation.*.json` examples (new conversation IDs, today's `dt=`) to `s3://<lake_bucket>/curated/` with the module key (`SSEKMSKeyId` from the bucket default), then runs one named query and prints the row count | F + 11 |
| 4 | 06 | `transcription_genesys_events` variable (default true): `count` on `genesyscloud_integration.eventbridge`, `terraform_data.wait_for_event_source`, the partner bus, the rule, its target and permission, and `terraform_data.org_transcription_setting`; outputs unchanged | `transcripts.try_it`: new UUID conversation ID; `TranscriptStore.remember(id, True)` (D8, its own ID only); invokes the analyzer with the EventBridge envelope the rule delivers, built from `transcription_event.utterance.json` (two synthetic utterances written for the sample, no story words) and `.ended.json`; reads back `UTT#` count and the `META` sentiment label | F + 06 |
| 5 | 07 | Override variables (1.1) only | `assist.try_it`: new conversation ID; writes 3 `UTT#` items into 06's transcript table (06's key layout, `store.py`) with synthetic in-module lines; `PutEvents` `UtteranceAnalyzed` per patient line and then `CallEnded` on 06's insights bus (from 07's copies of the schemas); waits up to 60 s for `SUG#` and `SUM` items in the assist table; prints counts, `red_flag` and the summary status | F + 06 (AWS-only) + 07 |
| 6 | 02 | Stand-ins when `local.wrapup_code_ids` from 01 is empty and `var.wrapup_code_ids` is null: `genesyscloud_routing_wrapupcode.standin` per active `follow_up` key (name "<Key title> (<d>)"), `genesyscloud_routing_queue.standin` "CareConnect Follow-up (<d>)" with those codes; `local.wrapup_code_ids` uses them; publish `try_queue_id` (empty string when unused) | `followup.try_it`: `--conversation-id` or a new callback on `try_queue_id`; replays `acw_event.ok.json` with that conversation, its participant, a real code ID and now; prints the outcome, workitem IDs and whether `FollowUpPlanned` was published; disconnects its callback | F + 02 |
| 7 | 05 | Override variables (1.1); stand-in `genesyscloud_routing_queue.standin` "CareConnect Triage (<d>)" when neither 01's queue nor `nurse_queue_id` is set; the trigger's queue filter uses the resolved ID | `triage.try_it`: tier 1 invokes the steps function with `ai_entry_point.request.ok.json`-shaped synthetic text through `on_request` (the governed summary; prints guardrail outcome, record ID, text length); tier 2 with `--conversation-id` invokes `run_triage` for a real message conversation in the queue and prints the level | F + 05 (tier 1); F + 01 + 05 (tier 2, live channel) |
| 8 | 09 | Optional 01, 06, 07 (manifest); stand-in queue "CareConnect Agent App (<d>)" when no 01 queue or override; stand-in buses `careconnect-<d>-09-insights`, `-assist` and tables `-09-transcripts`, `-09-assist` (06 and 07 key shapes, 09 key, TTL `expires_at`) when 06/07 outputs are absent and not overridden; publish `feed_insights_bus_name`, `feed_assist_bus_name`, `feed_transcript_table_name`, `feed_assist_table_name` | `agent_app.try_it`: creates a callback on the widget queue, waits for an agent to connect (the learner answers it with the widget open), then writes backlog items and publishes `UtteranceAnalyzed`, `AssistSuggested`, `CallSummarized` (AI-labeled) and `CallEnded` for that conversation from `schemas/examples`; disconnects its callback if no one answers in `--wait` seconds | F + 09 (live interaction is the lesson) |
| 9 | 10 | none (D7) | none | `journey_only: true`, `also_deploy: [01-front-door, 02-event-streaming]` |
| 10 | 03 | none; mark the meeting point (`infra/api.tf` or `handoff/handler.py` header) | `handoff.try_it`: a module-local copy of 01's `guest.py` (identical; a tooling test keeps the copies equal); opens a guest session on 01's `web_deployment_id`, sends the lines of `--script` (a JSON list the user writes, or `scripts/try.py` writes from the pack, in a git-ignored `.build/`) one per bot turn; then reads `careconnect.journey_step` from the conversation with 12's secret and prints whether the AVA was reached | F + 01 + 03 (channel is the lesson) |

Notes:

- **Synthetic sample text** for 06, 07 and 12 lives in the module (`src/<pkg>/try_it_samples.json` or constants in `try_it.py`), uses made-up details only and none of any pack's `story_terms`. The scenario swap check scans it. Module 09's sample `AssistSuggested` and `CallSummarized` carry the AI label.
- **Stand-in conditions** depend only on SSM lookups and override variables known at plan time, so `count` is stable. On `demo` and `labs` the upstream modules are present, so the counts are 0 and the plans show no new resources. That is checked with `terraform plan` before any apply (Component 11).
- **Module 06 in AWS-only mode** still needs module 12's secret (the analyzer's Genesys client is built at start). The driver's pre-marked `CONV#` item means no Genesys call is made for its conversation. Verify `terraform plan` works without `GENESYSCLOUD_*` set when `transcription_genesys_events = false`. If the Genesys provider still needs credentials to configure, say so in the README.
- **Callbacks (02, 09)** are created with `POST /api/v2/conversations/callbacks` on the module's own queue, and disconnected through `POST /api/v2/conversations/{id}/disconnect` when still waiting, using the same "waiting, no agent" test as `scripts/release/_queues.waiting_in` (copied into the driver, a few lines).

## Component 5: `scripts/try.py`

```
uv run scripts/try.py <NN-name> --params params/<d>.yaml [--plan] [--yes-to <NN,...>]
```

- `try_set(module, manifests) -> list[str]`: the transitive closure over non-optional `depends_on`, plus `try.also_deploy` (and their own required dependencies), ordered by `DEPLOY_ORDER` (the RUNBOOK order: 12, 08, 04, 03, 01, 02, 05, 06, 07, 09, 10, 11).
- `deployed(session, d, module) -> bool`: any parameter under `/careconnect/<d>/<module>/`.
- `missing_dependency_params(module, params, manifests) -> list[str]`: from `try.dependency_params`; non-empty stops with the exact YAML to add.
- `commands(module, params_path) -> list[list[str]]`: `params.py to-tfvars`, the module's pre-apply step (04 `src/build_agent.py`; 09 `npm ci && npm run build` with Node 22), `terraform -chdir=... init`, `terraform -chdir=... apply`, and the post-apply step (12 `set_secret`; 08 `scripts/load_ehr.py`).
- Before anything: `params.validate`; checks that `GENESYSCLOUD_*` is set (or prints the `genesys_env.sh` line); asks `apply <module>? [y/N]` before each module. `--plan` prints and exits 0.
- For 03 it writes `modules/03-agentic-self-service/.build/try-script.json` from the pack (`organization.yaml` `persona.demo_verification` and the first step 2 sample), which is git-ignored, and prints only its path. For 04 and 08 it writes `.build/try-verify.json` the same way.
- Last: prints the driver command from `try.driver`.
- Tests (`scripts/tests/test_try.py`): try sets for every module (12 → [12]; 07 → [12, 06, 07]; 03 → [12, 08, 03, 01]; 10 → [12, 08, 01, 02, 10] ...), skipping deployed modules with a stubbed SSM client, the `dependency_params` stop, the command list, `--plan` running nothing, and a "no" answer stopping.

## Component 6: README contract

- `REQUIRED_SECTIONS` gains "Try it on its own" after "Try it" (13 sections). Template: a "Try it on its own" section with the try set, the two commands, expected output, billable resources, the participant-data keys read, and the channel exception.
- New checks in `check_readmes.py`: `check_explore(text, module_dir)`. In the "What this demonstrates" section, there must be a line starting `**Where Genesys meets AWS:**` with a relative link `[...](<path>#L<a>-L<b>)` (or `#L<a>`), the file must exist in the module, `b` must be ≤ the file's line count, and lines a..b must contain "meet" (case-insensitive). There must also be a line starting `**See it run:**`.
- A `REQUIRE_DOORS` constant (False until Component 10) switches the new section and the Explore lines from "checked when present" to required.
- `modules/README.md` Section 4 lists 13 sections and the Explore lines; Section 2 documents `participant_data` and `try`; Section 6 makes the override variable a checked rule; Section 8 adds driver rules (synthetic in-module fixtures, prints IDs and outcomes only, unit tests); Section 11 adds teardown notes for driver artifacts and stand-ins.

## Component 7: `scripts/preflight.py`

```
uv run scripts/preflight.py --params params/<d>.yaml [--modules 12,08,07] [--try NN-name]
```

`--try` uses `try.try_set`; default is every module. One `Result(name, status: pass|fail|unknown, detail, fix)` per check:

| Check | How (read-only) |
|---|---|
| Parameters | `params.validate` |
| Tools | `uv --version`, `terraform -version` (≥ 1.9), `aws --version` (v2), `node --version` (22, only if 09 is chosen) |
| AWS account | `sts.get_caller_identity` equals `aws.account_id` when set; Region equals `aws.region` |
| Bedrock | `aws bedrock get-foundation-model-availability --model-id <base model of ai.model_id> --region <r>` (CLI, since the tooling's boto3 1.35 lacks the call): `authorizationStatus == AUTHORIZED` and `entitlementAvailability == AVAILABLE`; also the embedding model when 07 is chosen; `unknown` if the CLI lacks the command |
| Genesys token | `GENESYSCLOUD_*` env, or module 12's secret if deployed; `POST /oauth/token` (the only POST) |
| Org features | GETs only, per chosen module: web messaging `GET /api/v2/webdeployments/deployments` (01); AVA `GET /api/v2/agentic/virtualagents?pageSize=1` (03, 04); integration types `GET /api/v2/integrations/types/{id}` for `amazon-eventbridge-source` (02, 06), `embedded-client-app-interaction-widget` (09), `custom-rest-actions` (03, 04, 05, 08); transcription `GET /api/v2/speechandtextanalytics/settings` reusing 06's `check_org` rule (06); open messaging `GET /api/v2/conversations/messaging/integrations/open` (10); Task Management `GET /api/v2/taskmanagement/worktypes?pageSize=1` or the GA read the coder confirms (02). 403 or 404 → fail with the Section 8.3 feature name; other errors → unknown |
| OAuth roles | `GET /api/v2/oauth/clients/{client_id}` → role IDs → `GET /api/v2/authorization/roles/{id}` → permission policies; compare with `REQUIRED_PERMISSIONS[module]` (a table in the script, from RUNBOOK Section 3 and the modules' Prerequisites); a missing permission → fail with the role to add |

The coder confirms each Genesys endpoint against the org's API (a GET from the sandbox) before relying on it, and keeps only GET endpoints. Output: one line per result, then a summary. Exit 1 on any fail, 0 otherwise. Tests (`scripts/tests/test_preflight.py`) stub `subprocess.run`, the boto3 session and the Genesys transport. They check a fail exits 1, that `unknown` doesn't fail, that the client secret never appears in output, and that only GET calls are made after the token (the test transport records methods).

## Component 8: `scripts/demo_mode.py`

```
uv run scripts/demo_mode.py --params params/<d>.yaml                       # what it would do
uv run scripts/demo_mode.py --params params/<d>.yaml --apply --expect-records N [--presence available|on_queue]
```

1. Records: `reset_eval_records.main([... --deployment, --region, --pack])` as a dry run; with `--apply`, `... --apply --expect N`. It inherits R2's refusal on FHIR backends. It never removes loaded synthetic records (the reset's own selection).
2. Queues: `_queues.queue_ids`, `open_in_queues`, `waiting_in`, `disconnect(apply=args.apply)`.
3. Presence: find the user by `frontdoor.agent_email` (`POST /api/v2/users/search` is a read query; that call and the token are the only POSTs besides the queue disconnect), `GET /api/v2/users/{id}/routingstatus` and the presence; with `--apply`, `PATCH /api/v2/users/{id}/presences/PURECLOUD` to the primary `Available` presence (default) or `On Queue`. Prints the user ID only.
4. Demo script: prints the first `## Step` heading and its first numbered line from `journey/<pack>/demo-script.md`, with the file path.

Uses `_queues.GenesysApi` for Genesys. Tests (`scripts/tests/test_demo_mode.py`) cover: a dry run changes nothing (no write calls recorded); apply passes `--expect` through and stops on a mismatch; presence changes only with `--apply`; no email printed; the right demo-script line.

## Component 9: Docs

- **`AGENTS.md`** (repo root): purpose; the four doors with their commands (Explore: read the module README; Try: `preflight.py --try`, `try.py`, the driver; Run the journey: `preflight.py`, RUNBOOK, `demo_mode.py`; Make it yours: `journey/README.md` "Add a pack", `check_scenario_swap.py`, copy-out). Safety rules (Requirement 11.1). Where the rules live (`.kiro/steering/*`, `modules/README.md`, RUNBOOK Section 0). The command to run the checks.
- **Root README:** after the banners, a "Four ways in" table (door, for, needs, time, billable while deployed, how to tear down), then one short section per door with its commands. The journey and module tables stay; the dependency map is redrawn as the `investigation.md` option A map (foundation subgraph, dashed journey links); the status line stays.
- **RUNBOOK:** Section 1 runs `scripts/preflight.py` after `check_all`; new Section 11 "Try one module" (foundation, `try.py`, driver, teardown of the module, then the foundation); Section 6 gains "Before each demo: `scripts/demo_mode.py`"; Section 6.2's reset row notes R2.
- **`journey/dry-runs/e1-timed-deploy.md` Run A:** any module through `scripts/try.py`, stopping the clock when the driver's output matches the README's "Try it on its own".

## Component 10: Turning the rules on

After every module has its `try` block and README lines: `check_manifests.REQUIRE_TRY = True`, `check_readmes.REQUIRE_DOORS = True`, and the tests for both are updated. `check_all.py` passes (16 checks), and copy-out passes for every module.

## Component 11: Verification

**Local:** `check_all.py` (Node 22 on `PATH`, `CARECONNECT_*` unset) passes all 16 checks, including copy-out, after each feature.

**Live (after the merge to `main`, from the main checkout for `demo` and from `.worktrees/deploy-labs` for `labs`):**

1. For each changed module, `params.py to-tfvars`, then `terraform plan -out`. Expect no stand-in resources, no replacements, and only in-place changes the diff explains (new SSM outputs, variable defaults). Any other change is shown to a maintainer before apply. Modules 06 and 07 on `demo` are re-applied only after telling a maintainer.
2. Apply. Then `demo`: E7, E8, E10 (both suites), E11, E9, E14, the governance scan, E5 steps 1, 3 and 8. `labs`: E7, E8, E10. Demo agent off queue during the runs. Harness self-cleanup only.
3. The drivers, run as decided (`tasks.md`, live section).

## Decisions

| Topic | Choice | Why |
|---|---|---|
| Participant-data schema | One repo-level schema plus a manifest field | Checked by repo tooling like the manifest schema; the manifest field travels with a copied module; avoids seven copies of one schema |
| Read detection | Extend the regexes to the `outputs_of` and data-source patterns; don't rewrite 03, 05 and 09 | Leaves Terraform that's live on `demo` alone; 11 moves to the contract pattern because it changes anyway for its override variables |
| 06 mode switch | Parameter `transcription.genesys_events` | Configuration, not code (Principle 4); later applies keep the mode |
| 07 try set | 06 in AWS-only mode, not stand-ins in 07 | D4: producer mode where one exists; teaches the real pipeline with no repeated Terraform |
| 09 journey links | Stand-ins in 09 | 09 consumes two producers and needs a Genesys queue; stand-ins keep its try set to F + 09 |
| 01 and 03 drivers | Web messaging guest sessions; 03's guest client is a checked copy of 01's | `websockets` isn't allowed in `shared/` (stdlib plus boto3); the copy test stops drift |
| Verification answers | A local file named by `--verify-file`, written by `try.py` from the pack in the repo | Module code never reads `journey/`; values are never printed |
| Rules rollout | `REQUIRE_TRY` and `REQUIRE_DOORS` switched on last | Every feature leaves `check_all` green |
| Demo presence default | `available` | Off queue is the rule during evals; the demo script says when to go On Queue |
