# Standalone modules investigation (20 November 2026)

Read-only investigation of the CareConnect repo, branch `main`, HEAD `57e18b9`. No code, AWS or Genesys resources were changed.

Question: can each of the 12 modules work as its own small app that a new user deploys and tries alone, while all modules together still show the 8-step journey? Is the current structure set up for that?

## 1. Summary answer

**Not yet. The code is ready for it; the deploy and try paths are not.** Modules are code-independent: `lib/` is vendored, copy-out (E2) passes and contracts (E6) exist. To deploy and try them, though, they rely on two kinds of dependency that need different fixes:

1. **Platform dependencies (module 12).** Only three things from 12 matter, and they are small:
   - **The Genesys OAuth secret** (`genesys_secret_arn` plus `kms_key_arn`, which is only the key that encrypts that secret). Used at runtime by 02, 03, 05, 06, 10 and 11.
   - **Governed AI** (`guardrail_*`, `ai_audit_log_group*`, `ai_model_id`). Used by 04, 05 and 07.
   - **The log data protection policy and `ai_label`.** Every module already has a local fallback for both: `data-protection-policy.json.tftpl` exists in 02–11, and `ai_label` falls back to `"AI-generated"`.

   Module 12 costs about $1.40 a month, uses no Genesys provider, and is what the E10 harness (zero tolerance) runs against. Copying it into every module would add a lot of repeated code and governance risk for little gain.

2. **Journey-chain dependencies.** These are the real blockers for "try this module". They take three forms:
   - **Events and data from another module:** 07 needs 06's insights bus and transcript table. 09 needs 06 and 07. 10 needs 02's follow-up bus and 08's follow-up function.
   - **Genesys objects made by another module:** 02 needs 01's wrap-up codes. 05 and 09 need 01's queues.
   - **Undeclared conversation contracts:** participant-data keys set by module 01's flows (`careconnect.journey_step`, `careconnect.patient_ref`, `careconnect.intent`, `careconnect.verified`). Modules 06, 10, 02 and 11 read them at runtime. They appear in no `module.yaml` and no JSON Schema.

**Recommended direction, with the decisions left open (Section 5):**
- Make **12 + 08 a small "foundation"**. Both already deploy alone, and 08 is the module E1 already recommends.
- **Keep 12 required for the governed-AI modules** (04, 05, 07).
- **Mark 09's dependency on 12 optional.** It is already optional in practice.
- **Make journey-chain dependencies optional.** A module uses a stand-in resource when its upstream module is missing, and a **sample-input driver** built on the module's existing `schemas/examples/*.ok.json` contracts replays the upstream module's events.

With this, the deploy set to try any module is the foundation plus that module, except where the Genesys channel itself is the lesson (03 and 05 need a real message conversation, 06 and 09 a real interaction).

**Smaller fixes worth doing whichever option is chosen:**
- `09-agent-app/module.yaml` declares 12 as required, but `infra/main.tf` has no precondition on it and every value it reads from 12 has a default.
- The root README says every module deploys alone "and which other modules' outputs to supply as variables instead". Only 01, 02, 04, 06 and 10 have such override variables. 03, 05, 07, 09 and 11 have none, which goes against modules/README.md Section 6 ("offer an override variable so a copied module can run without the other module").
- `check_manifests.py` never checks the `optional` flag (the word doesn't appear in the script), so nothing enforces that an optional dependency has a fallback.

## 2. Evidence

### 2.1 What each module requires today

Sources: `modules/*/module.yaml` (`depends_on`), the `terraform_data` preconditions in `modules/*/infra/main.tf`, the override variables in `modules/*/infra/variables.tf`, and the "Try it" sections of each README.

| Module | Required (deploy) | Optional | Transitive deploy set | Extra to *try* it | Override variables today |
|---|---|---|---|---|---|
| 01 front door | 08 (`data_action_*`) | 03 | 08 | none (own test page) | `ehr_data_actions` |
| 02 event streaming | 12 (secret), 01 (`wrapup_code_ids`) | – | 12, 01, 08 | A real conversation wrapped up with a scenario code | `wrapup_code_ids`, `genesys_secret_arn`, `genesys_secret_kms_key_arn` |
| 03 agentic self-service | 12 (secret), 08 (data actions, writes on) | 04 | 12, 08 | 01 (the AVA is reached through 01's web messaging; E7/E8/E10 drive it that way) | none |
| 04 multi-agent | 12 (guardrail, audit, model), 08 (read/write function names) | – | 12, 08 | None for the bridge: the Admin > Integrations > Actions Test tab works with a `patient_ref` from 08. 03 and 01 are needed for the journey | `ehr_read_function_name`, `ehr_write_function_name` |
| 05 orchestration | 12 (secret plus governed AI), 01 (`queue_ids`, nurse queue) | – | 12, 01, 08 | A message conversation that enters the nurse queue (via 01) | none |
| 06 transcription | 12 (secret) | – | 12 | 01 voice entry: a call to the Nurse Line, and **01's `careconnect.journey_step` marker** (`src/transcripts/handler.py:38`, `MARKER_KEY`, "set by module 01 on every CareConnect conversation") | `genesys_secret_arn`, `genesys_secret_kms_key_arn` |
| 07 agent assist | 12 (governed AI), 06 (transcript table, KMS key, insights bus) | – | 12, 06 | 01 voice plus a live call | none |
| 08 EHR data | – | 12 (DP policy) | – | none (data action Test tab) | n/a |
| 09 agent app | 12 (`ai_label`, DP policy; **not enforced**), 01 (`queue_ids`), 06, 07 | – | 12, 08, 01, 06, 07 | A live voice call on the Nurse Line | none |
| 10 proactive engagement | 12 (secret), 08 (follow-up function), 02 (follow-up bus) | – | 12, 08, 01, 02 | A conversation **verified in 01** (planner reads `careconnect.patient_ref`, `src/reminders/planner.py:37,85`), then 08's `create_followup_grant` | `followup_bus_name`, `followup_function_arn`, `genesys_secret_*` |
| 11 lakehouse | 12 (secret) | – | 12 | Journey conversations, so that its queries return something meaningful (`src/ingest/mapping.py` `ATTRIBUTES` maps `careconnect.intent`, `journey_step`, `reason_code`) | none |
| 12 governance | – | – | – | none | n/a |

The precondition messages confirm these sets. Examples: 07 `main.tf:90,94` ("Deploy 12-governance first", "Deploy 06-transcription-sentiment first"); 09 `main.tf:82,86,90`; 10 `main.tf:76,80,84`; 05 `main.tf:89,93`.

### 2.2 Platform pieces vs journey-chain inputs

| Dependency | Kind | Consumers | Evidence |
|---|---|---|---|
| 12 `genesys_secret_arn`, `kms_key_arn` | Platform: the runtime Genesys Platform API credential | 02, 03, 05, 06, 10, 11 | `12-governance/infra/secrets.tf` (secret encrypted with `aws_kms_key.governance`). `12/infra/kms.tf` comment: "Module 12's own key: the shared secret, module 12's log groups... Other modules keep their own keys." Consumers grant `kms:Decrypt` on it only for the secret (for example `06/infra/iam.tf:70,76`) |
| 12 `guardrail_id/arn/version`, `ai_audit_log_group*`, `ai_model_id` | Platform: governed AI | 04, 05, 07 | `12/infra/bedrock.tf` (`aws_bedrock_guardrail.phi`), `12/infra/audit.tf`. IAM condition `bedrock:GuardrailIdentifier` (modules/README.md §10) |
| 12 `ai_label` | Platform (cosmetic) | 04, 05, 07, 09 | Defaults to `"AI-generated"` in every consumer's `main.tf` lookup |
| 12 `data_protection_policy` | Platform | all | Every module from 02 to 11 has `infra/data-protection-policy.json.tftpl` (all identical, MD5 `777045ca…`) and a `lookup(..., templatefile(...))` fallback. This is the **existing optional-12 pattern** (`08-ehr-data/infra/data-protection.tf`) |
| 12 `eval_guardrail_*`, `harness_system_prompt` | Platform (release evals only) | `scripts/release/_judge.py:36`, `e10_redteam.py:127` | E10 can't run without 12 |
| 08 data actions, read/write/follow-up functions | Foundation data (EHR) | 01, 03, 04, 10 | 08 is self-contained (12 optional) |
| 01 `wrapup_code_ids`, `queue_ids` | Journey chain (Genesys objects) | 02, 05, 09 | `02/main.tf:20`, `05/main.tf:29-30`, `09/main.tf:40-41` |
| 01 participant data `careconnect.*` | Journey chain (**undeclared** runtime contract) | 02 (degrades to `unknown`/`false`, `handler.py:88-93`), 06 (filters calls), 10 (needs `patient_ref`), 11 (fields) | No schema, no manifest field |
| 06 insights bus and transcript table | Journey chain (events plus data) | 07, 09 | `07/infra/eventbridge.tf:9-14` (`careconnect.transcripts`/`UtteranceAnalyzed`, `CallEnded`), `07/infra/iam.tf:21` |
| 07 assist bus and assist table | Journey chain | 09 | `09/infra/eventbridge.tf:9-10` |
| 02 follow-up bus | Journey chain | 10 | `10/infra/eventbridge.tf:15-18` (`careconnect.followup`/`FollowUpPlanned`) |
| 03 bot flow, 04 check action | Journey chain (optional already) | 01, 03 | already `optional: true` |

**Key point:** the CMK concern is smaller than the brief assumes. Every module that stores data already has its own customer-managed key (`kms.tf` in 02–11; modules/README.md §10 "A customer-managed KMS key per module"). The only shared key is the one protecting the Genesys secret.

### 2.3 Existing seams a sample-input driver can use

Each upstream payload already has a JSON Schema, plus valid and invalid examples checked by `check_contracts`. The examples are synthetic and live inside each module, so a driver that sends them keeps E2 intact and never reads `journey/`.

| Module | Input it needs | Contract (schema plus example) | Existing injection pattern |
|---|---|---|---|
| 02 | ACW (wrap-up) event | `02/schemas/acw_event.schema.json`, `examples/acw_event.ok.json` | `02/tests/sandbox/test_step7.py:148-150` invokes the function directly with a replayed event |
| 05 | Conversation entering the nurse queue | `05/schemas/run_triage.input.schema.json` (`{"conversation_id"}` only: "the triage workflow reads everything else it needs from Genesys Cloud") | `steps.on_request` takes `ai_entry_point.request` (E10 path) and skips Genesys; `gather` (`steps.py:169`) needs a real message conversation |
| 06 | Genesys transcription event | `06/schemas/transcription_event.schema.json`, `examples/transcription_event.utterance.json`, `.ended.json` | None yet; the bus is a partner bus (`06/infra/eventbridge.tf:44`), so a driver would invoke the analyzer. The `journey_step` marker check would also need a sample-mode seam |
| 07 | `UtteranceAnalyzed`, `CallEnded` on 06's bus, plus `UTT#` items in 06's table | `07/schemas/utterance_analyzed.schema.json`, `call_ended.schema.json` (copies of 06's). Key layout: `06/src/transcripts/store.py:3-5` (`pk=CALL#<id>`, `sk=UTT#<offset>#<id>`) | `07/tests/conftest.py` stubs `put_events`; the events carry no text (by design), so the driver must also write transcript items |
| 09 | 06 and 07 events, plus backlog tables | `09/schemas/utterance_analyzed`, `assist_suggested`, `call_summarized`, `call_ended` | The subscriber must be **an agent on a real Genesys conversation** (`09/src/agent_app/genesys_user.py:34-41`, `agent_on_conversation` checks `/users/me` and the conversation). This is good security and stays; the driver needs a real interaction (for example, a callback the driver creates to a queue) |
| 10 | `FollowUpPlanned` | `10/schemas/followup_planned.schema.json` (IDs only, no `patient_ref`) | `10/tests/sandbox/test_step7_reminders.py:97` uses `put_events` on 02's bus. The planner still needs `careconnect.patient_ref` from Genesys and a grant from 08 (`create_followup_grant.input`: "Exchanges a live patient_ref for a follow-up grant") |
| 11 | Genesys analytics conversation facts | `11/schemas/curated_conversation.schema.json` | Ingest invoke with a window (README Deploy); a sample driver could write curated rows to S3 so Athena can be tried without journey traffic |
| 04 | `check_prior_authorization` | `04/schemas/check_prior_authorization.input.schema.json`, `.ok.json` | Data action Test tab, `e11_delegation.py` |
| 08 | `verify_patient`, etc. | `08/schemas/*.input/.output` | Data action Test tab |

### 2.4 Genesys org features per module (`genesys_features`)

| Module | Features in module.yaml | Unavoidable to try it alone? |
|---|---|---|
| 01 | oauth_client, digital bot flows, inbound message flows, web messaging, queues, (inbound call flows) | Yes, all of them. Voice is optional |
| 02 | oauth_client, eventbridge_integration, task_management, wrapup_codes | Yes. The EventBridge integration is AppFoundry (an org admin installs it) |
| 03 | oauth_client, data_actions, agentic_virtual_agent, digital bot flows | Yes. Plus a channel to reach the AVA (01's web messaging today) |
| 04 | oauth_client, data_actions | Yes, data actions. AVA only for the journey |
| 05 | oauth_client, data_actions, architect_workflows, process_automation_triggers, routing_queues | Yes. A message conversation is needed for `gather` |
| 06 | oauth_client, eventbridge_integration, voice_transcription, call_recording | Only for the live path. A sample driver can exercise the AWS side without them |
| 07 | **none** | None. The only fully AWS-only module besides 12 (and 11's Genesys use is API reads) |
| 08 | oauth_client, data_actions, aws_lambda_data_actions | Yes, data actions |
| 09 | oauth_client, client_app_interaction_widget | Yes. Plus any live interaction on a queue the widget is scoped to |
| 10 | oauth_client, open_messaging, agentless_messaging, outbound campaigns (voice only) | Open messaging plus agentless. The inbox page is module 10's own |
| 11 | oauth_client, analytics_api | Yes (read-only) |
| 12 | oauth_client, audit_api | The AI Control Plane is a manual UI step |

Every module that calls Genesys needs an OAuth client. Today the documented way to load it (`scripts/genesys_env.sh`) reads it from **module 12's secret**, so even 08's in-repo Deploy section implies 12 first. 08's "From a copy" path exports `GENESYSCLOUD_*` directly instead (`08-ehr-data/README.md`, Deploy).

### 2.5 Contract and tooling facts that matter for a change

- `scripts/schemas/module.schema.json`: `depends_on[]` has only `module`, `outputs` and `optional`. Nothing records platform vs journey, the try-it deploy set, a driver, or the participant-data keys a module reads or writes.
- `scripts/check_manifests.py`: checks that published keys match SSM reads and that dependencies exist. It doesn't check `optional` against a fallback.
- `scripts/check_layout.py`: the allowed optional folders are `flows/`, `web/`, `policy/`, `src/`, `schemas/` and `pytest.ini`. A new `samples/` or `try/` folder needs a contract change (modules/README.md §1 says so).
- `scripts/check_readmes.py` `REQUIRED_SECTIONS`: a new README section (for example "Try it on its own") must be added there and in `scripts/templates/module-README.md`.
- `scripts/copy_out.py`: runs unit tests from a copy and doesn't deploy. Driver unit tests (with stubbed boto3) would run there automatically.
- `scripts/release/governance_scan.py:180-216` `BEDROCK_GUARDRAIL_REQUIRED` only checks that the `bedrock:GuardrailIdentifier` condition exists, not which guardrail it names. A module-local guardrail would pass the scan without anyone noticing, so the scan would no longer prove "module 12's guardrail".
- `scripts/release/ai_audit_report.py:111` hardcodes `/careconnect/<d>/12-governance/ai-actions`. A module-local audit group would be invisible to it.
- `scripts/release/e10_redteam.py:127` and `_judge.py:36` need 12's outputs (eval judge guardrail). E10 can't run without 12.

## 3. Per-module analysis: what standing alone takes, and the cost, security and governance effects

Effort: S is under 1 day, M is 1–3 days, L is more than 3 days, including tests and README.

### 08 EHR data: already standalone (S)
- Today it requires nothing. Its own data protection copy is the pattern the others follow.
- To try it, document the "From a copy" `GENESYSCLOUD_*` export as the primary single-module path (not `genesys_env.sh`). Optionally add a driver that runs `verify_patient` and `get_patient_context` with `schemas/examples` through the read function (no Genesys needed), next to the Test tab steps.
- Effects: none new. E1 Run A already uses it.

### 12 Governance: already standalone (S)
- A foundation piece. Its Try it already works alone (secret, masking canary, guardrail, E10 with 36 prompts).
- Change: README framing as "foundation, deploy once", nothing else.

### 01 Front door: foundation + 01 (S)
- Requires 08, which belongs to the foundation. No change needed beyond README framing. It is the channel module that most other "real" try paths use.

### 04 Multi-agent: foundation + 04 (S)
- Requires 12 (governed AI) and 08 (direct invokes). Both are in the foundation.
- Try it alone already works through the data action Test tab with a `patient_ref` from 08. Add a driver that calls 08 `verify_patient` and then the bridge with `check_prior_authorization.input.ok.json`.
- Security: the bridge's direct-invoke E10 path is gated by `ai_red_team_entry_points` (default false). Keep that; the driver should go through the data action path or the bridge's normal input, not the red-team entry.

### 03 Agentic self-service: foundation + 03 + 01 (S–M)
- Requires 12 (secret, for participant-data writes in `handoff/handler.py:85`) and 08 (writes on).
- The AVA is only reachable through a channel, and 01 is that channel. Either accept 01 in 03's try set (simplest, honest) or give 03 its own minimal web messaging deployment when 01 is absent (repeats 01's code, M–L, not recommended).
- E7/E8/E10 drive it through 01's messaging (`module.yaml` comment).

### 09 Agent app: manifest fix S; standalone from 06/07 L
- Fix now: `depends_on 12` → `optional: true`. Both values have fallbacks and there is no precondition. Manifest-only change.
- To try it without 01, 06 and 07:
  - (a) Use a queue of its own, or a `widget_queue_id` override variable, when 01 is absent.
  - (b) When 06 and 07 are absent, create stand-in buses and backlog tables with the same names and key shapes, encrypted with 09's own key, or accept override variables for them.
  - (c) A driver creates a real Genesys interaction the learner answers, for example a callback to that queue, then publishes `UtteranceAnalyzed`, `AssistSuggested` and `CallSummarized` for its conversation ID from `schemas/examples`, and writes backlog items.
- The agent-on-conversation check stays. It is the security point of the module.
- Effects: stand-in tables hold synthetic transcript text, so they need the module CMK and TTL. They must be torn down by 09's Terraform (E15). The `AI-generated` label must stay on the sample summaries (healthcare rule).

### 07 Agent assist: M
- Requires 12 (governed AI: keep required) and 06.
- Options:
  - (a) **06 gets an AWS-only mode** (Genesys integration off; see 06 below), so the try set for 07 is 12, 06 (AWS-only), 07, plus a "synthetic call" driver. This teaches the real pipeline and repeats no code.
  - (b) 07 creates a stand-in transcript table and bus when 06 is absent, and its driver writes `UTT#` items and puts `UtteranceAnalyzed`/`CallEnded`. This repeats about 40 lines of 06's storage and bus Terraform.
- Either way the model calls stay governed (12's guardrail; the IAM condition is unchanged). E9 and E10 run as today, since they invoke the functions directly.
- With a driver, 07 is the one module whose full Try it works with **no Genesys org at all**.

### 06 Transcription and sentiment: M
- Requires 12 (secret) only. The live path needs 01's voice entry plus the `careconnect.journey_step` marker.
- To stand alone:
  - A flag that skips `genesyscloud_integration.eventbridge` and the partner bus, keeping the insights bus, table and analyzer.
  - A driver that invokes the analyzer with `transcription_event.utterance.json` and `.ended.json`, carrying synthetic text written for the sample.
  - A sample-mode seam for the marker filter (`handler.py:99-100`). Today an unmarked conversation is dropped, which is correct for the live path.
- Security: the seam must not let live, unmarked calls through. For example, the driver pre-writes the `CONV#<id>/META careconnect=true` item (`store.py:5`) only for its own synthetic conversation IDs. A global "accept all" flag would be unsafe. This is an open decision (D8).
- Comprehend Medical gets synthetic text only.

### 02 Event streaming: M
- Requires 12 (secret) and 01 (wrap-up codes).
- To stand alone: when 01 is absent, create its own wrap-up codes and a small queue they're assigned to, from the same `follow_up` scenario input. The workitem path already degrades when 01's participant data is missing (`intent=unknown`, `verified=false`).
- Driver: replay `acw_event.ok.json` with a real wrap-up code ID through `lambda.invoke`, as `test_step7.py:148-150` already does. A live try still needs any conversation wrapped up in the org.
- Effects: one more Genesys queue and wrap-up codes named "(<deployment>)", destroyed by 02's Terraform. Workitems created by the driver must be listed in Teardown (the README already names demo workitems).

### 05 Orchestration: M–L
- Requires 12 (secret plus governed AI; keep 12) and 01 (nurse queue).
- To stand alone: a `nurse_queue_id` override variable, or its own triage queue when 01 is absent.
- Driver, two tiers:
  - (i) Run the rules and governed-summary part with synthetic patient texts through the existing `on_request` path. That is the E10 entry point, so it needs a non-red-team variant or a documented "try" input.
  - (ii) The full path needs a real message conversation entering the queue, which needs some inbound message route, normally 01's.
- Effects: the Genesys write-back (participant data, priority) can't be simulated without a conversation. Keep tier (ii) in the journey path.

### 10 Proactive engagement: L
- Requires 12 (secret), 08 (follow-up grant and contact) and 02 (bus).
- The chain behind it: `FollowUpPlanned` (02), then `careconnect.patient_ref` from the Genesys conversation (01), then `create_followup_grant` (08 needs a live verification session), then `get_followup_contact` at send time. That chain is the minimum-necessary design (`FollowUpPlanned` deliberately carries no patient reference).
- To stand alone:
  - When 02 is absent, create its own `careconnect.followup` custom bus (S).
  - A driver puts `followup_planned.ok.json` (as `test_step7_reminders.py:97` does).
  - **A patient_ref seam:** for example, the driver verifies a synthetic persona through 08 and stores the `patient_ref` against its synthetic `conversation_id` in 10's own table, which the planner checks before Genesys.
- Security and governance: this seam touches the "minimum necessary" and "confirm before changing records" rules. It must accept only driver-written, short-TTL entries and never take a `patient_ref` from the event. Decision D7.
- Open messaging needs no phone numbers, and the inbox page is 10's own, so the delivery side already stands alone.

### 11 Lakehouse analytics: S–M
- Requires 12 (secret) only.
- To stand alone, add a driver that writes a few synthetic `curated_conversation` rows (schema exists) into the lake prefix, so the saved Athena queries can be tried without journey traffic. Live ingest still works on any org conversations, but the CareConnect fields would be empty.
- Effects: synthetic rows only, stored in S3 under the module KMS key, removed on destroy.

### Cross-cutting cost, security and governance effects

- **KMS:** no extra keys under any option. Each module already has its own CMK.
- **Genesys secret:**
  - Making 12 optional needs either an override variable (already in 02, 06, 10) or a per-module secret.
  - A per-module secret adds $0.40 a month each and N copies of one OAuth client credential. Rotation then has to happen in N places, and the credential has a larger footprint.
  - The override variable pointing at an existing secret keeps one credential. Least privilege is unchanged: each role gets `GetSecretValue` on that ARN and `kms:Decrypt` on its key.
- **Guardrail per module:**
  - Guardrails have no idle cost, but per-module guardrails mean three copies of `bedrock.tf` and its config test (`12/tests/test_guardrail_config.py` guards the input/output masking direction bug found in the sandbox on 28 Oct).
  - E10 and the audit report expect 12, and `governance_scan` couldn't tell a local guardrail from the governed one.
  - **Evidence favors keeping 12 required for 04, 05 and 07** (E10 and E14 are zero tolerance; Principle 6).
- **AI audit:** a local fallback group would need `ai_audit_report.py` and `governance_scan.py` changes, and splits the "one audit trail" teaching point of step 6.
- **E13:**
  - Stand-ins must read names and IDs from variables or outputs, never hardcode them (`check_hardcoded`).
  - Drivers must take the deployment name and Region from arguments or `terraform output`.
  - Sample conversation UUIDs in `schemas/examples` are synthetic, not Genesys object IDs, so no `allow-hardcoded` marker is needed.
- **E14:**
  - Drivers must log through the `logs` helper (IDs and outcomes) and never print sample text.
  - Sample text for 06 and 07 must be obviously synthetic, with made-up details only (the healthcare rule).
  - `log_scan.py` covers the new functions automatically if they follow the naming.
- **E15:**
  - Stand-in resources live in the module's own Terraform, so `destroy` removes them.
  - Driver-created Genesys artifacts need Teardown notes: callbacks and conversations can't be deleted, but they are harmless; workitems need cleanup.
  - EventBridge Scheduler entries from 10 auto-delete (`ActionAfterCompletion=DELETE`).
- **E10:** unchanged if AI modules keep 12. Any driver must call through the governed helper, never `bedrock-runtime` directly.

## 4. Target structure: options compared

**A. Foundation (12 + 08) plus optional journey links (recommended for consideration).** 12 and 08 are deployed once, in about 10 minutes from the READMEs (08 apply about 2 minutes plus the loader; 12 apply plus `set_secret`). Every other module needs only the foundation. Journey-chain dependencies become optional, with stand-ins or overrides plus a sample driver.

**B. 12 optional everywhere.** Each module carries local fallbacks for the secret, guardrail and audit, and 08 is optional where possible.

**C. Status quo plus documentation.** Keep the dependencies, and publish per-module "try sets" and a deploy script.

| Dimension | A. Foundation 12+08 | B. 12 optional everywhere | C. Status quo plus docs |
|---|---|---|---|
| Teaching value | High. Step 6 (governance) and the EHR are taught once and reused; each module's lesson is its own pattern | Mixed. Each module also teaches a cut-down governance copy, and the "governance across every step" story weakens | Low for single modules (09 needs five modules) |
| Cost (idle) | Foundation ~$2.80/month plus each module's ~$1 CMK | Plus $0.40/month per module secret; guardrails free at idle | Same as today |
| Security / governance | One credential, one guardrail, one audit trail; E10 unchanged | N credential copies and N guardrails; `governance_scan` and `ai_audit_report` need changes; higher E10 and E14 risk | Unchanged |
| Repeated code | Small: stand-in buses, tables and queues (tens of lines each) plus drivers | Large: secret, guardrail, audit and set_secret in 6–9 modules | None |
| E1 (≤ 30 min, one module) | Achievable for most: about 10 minutes of foundation plus 1–10 minutes of module apply (09: 5–10 for CloudFront) | Achievable, but each module's README grows | Fails for 09 and 10, at risk for 07 and 02 |
| E2 (copy-out) | Unchanged; drivers are inside module folders | Unchanged | Unchanged |
| Principle 2 | Fits: "depend on deployed outputs, declared in the manifest", and the foundation is a declared output dependency | Fits, at higher cost | Fits (literally), misses the intent |

### Redrawn dependency map (option A)

Solid arrows are required. Dashed arrows are optional (the module uses a stand-in or override, and its driver supplies sample input).

```mermaid
flowchart BT
  subgraph F["Foundation (deploy once)"]
    M12["12 Governance<br/>secret · guardrail · AI audit · DP policy"]
    M08["08 EHR data"]
  end
  M08 -.-> M12
  M01["01 Front door"] --> M08
  M01 -.-> M03
  M03["03 Agentic self-service"] --> M12
  M03 --> M08
  M03 -.-> M04
  M04["04 Multi-agent"] --> M12
  M04 --> M08
  M02["02 Event streaming"] --> M12
  M02 -. "wrap-up codes (own if absent)" .-> M01
  M05["05 Orchestration"] --> M12
  M05 -. "nurse queue (own if absent)" .-> M01
  M06["06 Transcription"] --> M12
  M06 -. "voice + journey_step (sample driver)" .-> M01
  M07["07 Agent assist"] --> M12
  M07 -. "transcripts (06 AWS-only or stand-in)" .-> M06
  M09["09 Agent app"] -.-> M12
  M09 -. "queue" .-> M01
  M09 -. "events" .-> M06
  M09 -. "events" .-> M07
  M10["10 Proactive engagement"] --> M12
  M10 --> M08
  M10 -. "FollowUpPlanned (own bus if absent)" .-> M02
  M11["11 Lakehouse analytics"] --> M12
```

The "try" set for each module under option A:

| Module | Try set (A) | Sample driver input |
|---|---|---|
| 01 | F + 01 | none (test page) |
| 02 | F + 02 | `acw_event.ok.json` |
| 03 | F + 03 + 01 | none (chat) |
| 04 | F + 04 | `check_prior_authorization.input.ok.json` (after 08 `verify_patient`) |
| 05 | F + 05 (rules + summary tier); F + 01 + 05 for the full path | synthetic patient texts; `run_triage.input` with a real conversation |
| 06 | F + 06 | `transcription_event.utterance/.ended.json` |
| 07 | F + 06 (AWS-only) + 07, or F + 07 with a stand-in | synthetic call: transcript items plus `utterance_analyzed`, `call_ended` |
| 08 | 08 | `verify_patient` / `get_patient_context` examples |
| 09 | F + 09 | `utterance_analyzed`, `assist_suggested`, `call_summarized`, `call_ended`, plus a driver-created callback |
| 10 | F + 10 | `followup_planned.ok.json` plus a patient_ref seam (D7) |
| 11 | F + 11 | `curated_conversation` rows |
| 12 | 12 | E10 harness, masking canary |

### One-command "try this module" path (README shape)

To match the existing two Deploy paths ("From the CareConnect repo" / "From a copy of this folder"), each README's Try it section would gain a first block like:

```bash
# From the CareConnect repo: deploy the foundation once, then this module, then send sample input
uv run scripts/try.py 07-agent-assist --params params/<d>.yaml        # prints the deploy set, asks before each apply
(cd modules/07-agent-assist && uv run python -m assist.try_it --deployment <d> --region <aws-region>)
```

Notes on this shape:
- `scripts/try.py` would be repo tooling. It reads `depends_on`, skips modules already published in SSM, and runs `params.py to-tfvars` plus `terraform apply` for the rest, with confirmation.
- The in-module `try_it` would work from a copy (E2).
- The exact command shape is decision D5.

### Fit with Principle 2 and Builders Hub (10.2)

- **Principle 2** already allows output dependencies declared in the manifest. Option A makes them fewer and explicit. The foundation is the only required set, and journey links become optional.
- **Builders Hub publishing (10.2, still open, decided by the Genesys Developer Center)**: under A, each module blueprint would state "Prerequisite: the CareConnect foundation blueprint (12 + 08)". That is a familiar blueprint pattern (a prerequisite blueprint). Under B, each blueprint is self-contained but larger.
- This should be raised with the Developer Center when 10.2 is discussed. The format choice could favor A or B.

## 5. Open decisions (not chosen here)

| # | Decision | Options | Notes from the evidence |
|---|---|---|---|
| D1 | Shape of the platform layer | Foundation 12 + 08 / 12 only / 12 optional everywhere | 08 is needed by 01, 03, 04 and 10, and is E1's recommended first module |
| D2 | Genesys OAuth secret when 12 is absent | Keep 12 required / override variable to an existing secret (pattern in 02, 06, 10) / per-module secret | Per-module secret: $0.40/month each, N credential copies, rotation in N places |
| D3 | Governed AI for 04, 05, 07 | Keep 12 required / module-local guardrail and audit | E10 harness, judge guardrail and `ai_audit_report` are tied to 12; `governance_scan` couldn't tell guardrails apart |
| D4 | How journey links become optional | Stand-in resources in the consumer / AWS-only mode in the producer (06) / override variables only / driver only | Stand-ins repeat a little Terraform; producer modes repeat none and teach the real pipeline |
| D5 | Driver location and command | `src/<pkg>/try_it.py` (no layout change) / new `samples/` or `try/` folder (needs `check_layout` + modules/README §1) / repo-level `scripts/try.py` only (fails copy-out use) | |
| D6 | Participant-data contract | Formalize `careconnect.*` keys as a schema plus a manifest field (`participant_data: {reads, writes}`) / leave as README text | Today it is undeclared and read by 02, 06, 10 and 11 |
| D7 | Module 10 `patient_ref` seam for standalone | Driver-written short-TTL mapping in 10's table / keep 10 journey-only (try set F + 01 + 02 + 10) | Touches minimum-necessary design; never accept `patient_ref` in the event |
| D8 | Module 06 CareConnect marker in sample mode | Driver pre-marks its own synthetic conversation IDs / flag that skips the check (unsafe for live calls) / journey-only | |
| D9 | README contract | New required section "Try it on its own" / extend "Try it" | `check_readmes.REQUIRED_SECTIONS` and the template change if new |
| D10 | Publishing unit | Foundation blueprint plus 10 module blueprints / 12 self-contained blueprints | Depends on 10.2 (Developer Center) |

## 6. Recommendations and migration order

These are recommendations only; nothing has been implemented.

**Do regardless of D1–D10 (small, accuracy fixes):**
1. `modules/09-agent-app/module.yaml`: mark `12-governance` `optional: true`. It is already optional in the infra (S).
2. Root README "How the modules depend on each other": reword "Each module also deploys alone ... which other modules' outputs to supply as variables instead". Only 01, 02, 04, 06 and 10 have override variables. Alternatively, add the missing override variables (next item).
3. Add the modules/README §6 override variables where missing:
   - 03: secret and 08 actions.
   - 05: secret and nurse queue.
   - 07: 06 outputs.
   - 09: queue and 06/07 outputs.
   - 11: secret.

   Same pattern as `02/infra/main.tf:20-23` (S each).
4. `scripts/check_manifests.py`: for each `optional: true` dependency, require that its reads have a fallback (`lookup` default or a `var.* != null` override). For each required dependency, require a precondition naming the module. This stops manifest drift like item 1 (S–M).
5. Document the `careconnect.*` participant-data keys in modules/README.md (minimum) even before D6 (S).

**Migration order if option A is chosen** (each step leaves the journey working; effort per module):

| Order | Module | Work | Effort |
|---|---|---|---|
| 1 | 12, 08 | "Foundation" framing in both READMEs and RUNBOOK; 08 driver | S |
| 2 | 01, 04 | README: try set = foundation + module; 04 driver (verify, then check) | S |
| 3 | 11 | Sample curated rows driver | S–M |
| 4 | 06 | AWS-only flag; synthetic transcription driver; D8 seam | M |
| 5 | 07 | Optional 06 (per D4); synthetic call driver | M |
| 6 | 02 | Own wrap-up codes and queue when 01 absent; ACW replay driver | M |
| 7 | 05 | Queue override or own queue; rules + summary try tier | M–L |
| 8 | 09 | Optional 01, 06, 07; stand-ins or overrides; callback plus sample feed driver | L |
| 9 | 10 | Own bus when 02 absent; FollowUpPlanned driver; D7 seam | L |
| 10 | 03 | README: try set foundation + 01 + 03 (no code) | S |
| 11 | repo | `scripts/try.py` (D5); dependency map in README; RUNBOOK "try one module" section; E1 Run A list extended | M |

**Contract changes these steps would need:**
- `scripts/schemas/module.schema.json`:
  - Add a `kind` to `depends_on` items (`platform` / `journey`).
  - Add an optional `try` block (`requires`, `driver`, `inputs` naming schema files).
  - If D6 is chosen, add `participant_data` (`reads`, `writes`).
- `scripts/check_manifests.py`: optional-fallback and precondition rules (above); verify `try.inputs` name existing schemas and examples.
- `scripts/check_layout.py` and modules/README §1: only if D5 picks a new folder.
- `scripts/check_readmes.py` and `scripts/templates/module-README.md`: only if D9 adds a section.
- modules/README.md:
  - §2: document the new manifest fields.
  - §6: make "offer an override variable" a checked rule.
  - §8: drivers use synthetic in-module fixtures and log nothing patient-like.
  - §10: unchanged if D3 keeps 12; a full rewrite of "Governed AI" if not.
  - §11: teardown notes for driver-created Genesys artifacts.
- `scripts/release/ai_audit_report.py`, `governance_scan.py`, `e10_redteam.py`: unchanged under A with D3 = keep 12. They need changes under B.
- `journey/dry-runs/e1-timed-deploy.md` Run A: extend the module list once the try sets exist.

## 7. Limits of this investigation

- I didn't verify whether Genesys Cloud offers an in-product preview channel for AVAs that could replace 01 in 03's try set. That needs a check against current Genesys documentation (E19).
- Deploy times come from the module READMEs, not from new measurements. Module 12's apply time isn't stated in its README.
- I didn't check whether EventBridge accepts `PutEvents` to a partner event bus. The 06 driver proposal invokes the analyzer instead, so it doesn't depend on that.
