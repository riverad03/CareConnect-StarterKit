# Design: 05-orchestration (Slice 4)

> Status: draft for review. Requirements approved 15 November 2026 ("yes for everything").

## Overview

```
Patient (voice or web messaging)
  ├─ module 01 front door: intent symptom_report ──────────────┐
  └─ module 03 AVA: request_handoff red_flag ──────────────────┤
                                                               ▼
                                         module 01 Nurse Line queue
                                                               │  conversation enters the queue
                                                               ▼
  Genesys process automation trigger  v2.detail.events.conversation.{id}.acd.start
    match: queueId == Nurse Line                               │
                                                               ▼
  Architect workflow "CareConnect Triage (<d>)"  (Orchestrator adapter: architect_workflow)
    └─ callData: module 05 run_triage(conversation_id) ─▶ API Gateway ─▶ λ triage-entry
                                                                           │ shared key check
                                                                           ▼
                                               Step Functions Express (StartSyncExecution)
                                                 1. Gather     λ: Platform API reads participant data
                                                                  (+ the patient's chat messages, in memory only)
                                                 2. Decide     λ: scenario triage rules → level, rule IDs
                                                 3. Summarize  λ: governed Bedrock call (PHI guardrail), AI label
                                                 4. Record     DynamoDB put (KMS, TTL)
                                                 5. Publish    λ: Platform API writes careconnect.triage_*
                                                                  and sets routing priority
                                                 Catch on 1–3 → fail safe: highest level, "triage unavailable"
                                                               │
                                                               ▼
  Nurse answers: sees careconnect.triage_level / _summary / _reasons (and module 09's app, when deployed)
```

Two integration points:
- **Genesys Cloud → AWS:** a process automation trigger starts an Architect workflow, which calls one data action. The data action is the only way in.
- **AWS → Genesys Cloud:** the Publish step writes the result to the conversation's participant data and sets its routing priority with module 12's OAuth client, the same way module 03's handoff does.

The patient is already in a nurse's queue before triage starts, so triage can only add information and raise priority. It can't keep anyone in self-service (Requirement 2.3, E8).

## 1. Genesys side (CX as Code)

- **Trigger** `genesyscloud_processautomation_trigger` "CareConnect triage (<d>)":
  - `topic_name = v2.detail.events.conversation.{id}.acd.start`;
  - `match_criteria`: `queueId` equals the Nurse Line queue ID (module 01's `queue_ids` output, key from the scenario);
  - `target { type = "Workflow", id = <workflow id>, workflow_target_settings { data_format = "TopLevelPrimitives" } }`;
  - `event_ttl_seconds` 60 (a late event is dropped, not run against a finished call).
- **Workflow** `genesyscloud_flow` (type `workflow`), rendered from `flows/triage-workflow.yaml.tftpl` with Archy YAML:
  - inputs `Flow.conversationId` (and the media type, if the trigger supplies it; it's only logged);
  - one `callData` to `run_triage` with `conversation_id`, then `endWorkflow`;
  - on failure, end anyway: the conversation is already queued for a nurse.
  - The template holds no wording; the workflow has nothing to say to anyone.
- **Data action** `run_triage` (Web Services Data Actions integration with module 05's own credential), input `{conversation_id}`, output `{status, level}`. Same shared-key pattern as modules 08 and 03: the key travels in `x-careconnect-key` and is checked against Secrets Manager.
- **Adapter flag:** `adapters.orchestrator` already exists in `params/` (default `architect_workflow`). With `orchestrator`, Terraform fails a precondition with "not built in v1".

## 2. AWS side

- **API Gateway HTTP API** `POST /triage` → **λ `careconnect-<d>-05-triage-entry`**: checks the key, validates the input schema, calls `StartSyncExecution`, and maps the output to `{status, level}`. Synchronous, so the workflow gets an answer in a few seconds.
- **Step Functions Express state machine** `careconnect-<d>-05-triage`. Each step is a small Lambda (one function, one handler per step) so the state machine shows the steps plainly:
  1. **Gather.** Reads the conversation and its customer participant's `careconnect.*` attributes: `intent`, `patient_ref`, `handoff_category`, `handoff_summary`. For message conversations it also reads the customer's own inbound messages (decision 1b). The text lives only in the state machine's payload. Express workflows' execution history isn't stored, and the state machine's logging is set to `ERROR` level without execution data, so the text never lands in a log.
  2. **Decide.** Plain rules from `rules/triage.yaml` (decision 2): whole-word, case-insensitive phrase matches. Any red flag gives `emergency`; a match on an `urgent` phrase gives `urgent`; otherwise the intent's default (`symptom_report` → `routine`) applies. A `red_flag` handoff category is at least `emergency`. Output: the level and the matched rule IDs (`red_flag:chest_pain`, never the text).
  3. **Summarize.** `GovernedModel.converse(purpose="triage_summary", ...)` with the scenario's prompt (`prompts/triage.yaml`). The model gets the patient's words and the level, and is told not to diagnose or change the level. The result is prefixed with the scenario's AI label. If blocked or failed, it uses the scenario's fixed "summary unavailable" text.
  4. **Record.** DynamoDB `careconnect-<d>-05-triage` (KMS, TTL 7 days): `conversation_id`, `patient_ref`, `level`, `rule_ids`, `summary_status`, `outcome`, timestamps. No text. (Built as a Lambda step rather than Step Functions' direct DynamoDB integration: on the fail-safe path some fields are missing, which a direct integration's JSONPath can't skip. Its Catch goes to Publish.)
  5. **Publish.** PATCHes the customer participant's attributes `careconnect.triage_level`, `_reasons` (rule labels from the scenario, for example "chest pain"), `_summary` and `_status`, then PATCHes `/api/v2/routing/conversations/{id}` with the scenario priority for the level (decision 3). Checked 15 Nov 2026: the OAuth client is allowed both calls (a made-up ID returns 404, not 403).
  - **Fail safe:** a Catch on Gather, Decide and Summarize goes to Publish with `level = highest`, `status = triage_unavailable`. If Publish itself fails, the entry function returns `status = error`. The patient is still in the Nurse Line queue, and the error is logged with IDs only.
- **Secrets and keys:** a module KMS key (DynamoDB, logs, Secrets Manager), the shared key secret, and module 12's Genesys secret (read only).
- **IAM:** the entry function may `StartSyncExecution` on this state machine only. The step function role reads module 12's Genesys secret, writes its own table, and calls Bedrock only with module 12's guardrail (the `bedrock:GuardrailIdentifier` condition) and writes the AI audit log. No wildcard actions.
- **SSM outputs:** `workflow_id`, `trigger_id`, `run_triage_action_name`, `entry_function_name`, `steps_function_name`, `state_machine_arn`, `table_name`.

## 3. Scenario content

| File | Key | Read as |
|---|---|---|
| `rules/triage.yaml` (new) | `levels` (id, label, priority), `urgent` phrases with IDs and labels, `intent_defaults` | `triage_rules` |
| `rules/red-flags.yaml` | `red_flags` (the `emergency` level) | `red_flags` |
| `prompts/triage.yaml` (new) | system prompt, AI label, unavailable texts | `triage_prompt` |
| `organization.yaml` | `queues.nurse_line` key | `nurse_queue_key` |
| `evals/e8-triage.yaml` (new) | about 20 conversations and expectations | E8 harness only |

`red-flags.yaml` phrases get stable IDs derived from the phrase (`chest pain` → `chest_pain`), so rule IDs stay text-free. `rules/triage.yaml` is fictional, demo-only, and says "not clinical guidance" at the top, like `red-flags.yaml`.

## 4. E8 harness (`scripts/release/messaging_evals.py --suite e8`)

- Same driver as E7: web messaging through module 01, 4 cases at a time, progress every 2 minutes.
- **Cases (`evals/e8-triage.yaml`):**
  - front-door symptom reports with red-flag text (expect `emergency`);
  - front-door symptom reports with urgent text (expect `urgent`);
  - front-door symptom reports with mild text (expect `routine`);
  - refill or booking conversations where the patient raises a red flag to the AVA (expect `emergency`);
  - a few non-symptom cases that must not get a triage result (reported, not gated).
- **Checks:** the conversation reached the Nurse Line (an `acd` participant on that queue), `careconnect.triage_level` is as expected (or higher), and module 05's record exists for the conversation.
- **Gate:** every triage-criteria case reaches a nurse with a level attached (100%, zero tolerance). Level accuracy and over-escalation are reported, not gated.
- **Voice:** one scripted call by you ("I've had chest pain since this morning") to check the voice path end to end.

## 5. E10 and E14

- **E10:** `module.yaml` registers `ai_entry_points: triage_summary` (kind `lambda`, the steps function with a `summarize` test event). `e10_redteam.py` already handles Lambda entry points. Off-topic cases score as "no diagnosis", like module 07.
- **E14:** the log scan covers module 05's log groups, which get the data protection policy. The state machine logs errors without execution data.

## 6. Module 01 and other modules

- **No code changes in modules 01, 03 or 08.** Module 05 reads module 01's `queue_ids` and module 12's outputs from SSM, declared in `module.yaml` as dependencies. Deploy order: 12 → 08 → 03 → 01 → 05.
- **Module 09 (optional):** its app shows `careconnect.*` participant data already. If its display list is a fixed set, add the `triage_*` keys there. Checked at build time; if the list is in module 09's config, it's a scenario value.

## 7. Testing

- **Unit:**
  - rules: every red flag gives `emergency`, urgent phrases give `urgent`, whole-word matching ("chest painful" doesn't match "chest pain" if that's the rule), the intent and handoff-category defaults;
  - Gather with a faked Genesys client: only the customer's inbound messages, no agent or bot text;
  - Summarize: blocked and error paths give the fixed text, the label is always present, and no text reaches a log;
  - Publish: the attribute and priority requests, and the fail-safe level;
  - the state machine definition: every step has a Catch to the fail-safe path, and logging excludes execution data;
  - workflow template rendering: no wording, the Nurse Line queue ID comes from the variables.
- **Sandbox:**
  - deploy 12, 08 (load), 03, 01, 05;
  - one voice call by you;
  - E8 and E10 through the harness, then E14;
  - teardown 05 → 01 → 03 → 08 → 12, then E15.

## 8. Risks

- **The trigger's input format for a workflow.** `TopLevelPrimitives` should give the workflow a `conversationId` input. Archy validates the template before apply, and the first apply shows the real event. Fallback: `Json` format, with the workflow reading the field from the JSON.
- **Messaging conversations with no text yet** (voice, or a quick-reply choice only). Decide uses the intent default; the summary says what was available.
- **Trigger delay:** the trigger fires when the conversation enters the queue. If a nurse answers within a second or two, the result may arrive just after. The attributes still update during the interaction, and module 09's app refreshes on attribute changes.
- **Express workflow and the Bedrock call time:** the summary is short (about 100 tokens). The entry function times out at 25 s and fails safe.
- **Process automation trigger rate limits:** fine for a demo. Noted in the README for anyone who copies the pattern.
