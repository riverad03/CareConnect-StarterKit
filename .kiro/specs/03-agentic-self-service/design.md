# Design: 03-agentic-self-service (Slice 4)

> Status: draft for review. Requirements approved 12 November 2026 ("yes for everything").

## Overview

```
Web messaging ─▶ module 01 inbound message flow
                   ├─ module 01 front door bot (verification, intent)      unchanged
                   ├─ [verified, self-service intent, module 03 deployed]
                   │     └─ callDigitalBotFlow ─▶ module 03 self-service bot flow
                   │                                └─ callAgenticVirtualAgent ─▶ CareConnect AVA
                   │                                       tools (data actions):
                   │                                         module 08: get_patient_context, list_active_medications,
                   │                                                    prepare_medication_request, list_available_slots,
                   │                                                    prepare_appointment, confirm_change
                   │                                         module 03: request_handoff ─▶ API Gateway ─▶ λ handoff
                   │                                                    └─ Platform API: participant data
                   │                                                       careconnect.handoff_route / _reason
                   ├─ Get Participant Data careconnect.handoff_route
                   └─ handoff: transfer to that queue · contained: disconnect · other: transfer as before
```

Two integration points:
- **Genesys Cloud → AWS:** the AVA's tools are data actions. Module 08's already exist and enforce confirmation. Module 03 adds one, `request_handoff`.
- **AWS → Genesys Cloud:** the handoff function writes the route and reason to the conversation's participant data through the Platform API. The calling flow reads them after the AVA exits (the Meridian lesson: after a handoff the bot flow's own branches don't run).

## 1. The AVA (CX as Code)

- `genesyscloud_agentic_virtual_agent` "CareConnect Patient Assistant (<d>)".
- `genesyscloud_agentic_virtual_agent_version`:
  - `role`, `instructions`, every tool `description`, `input_instructions` and `output_instructions`, the `events` messages and the custom `guardrails` come from the scenario pack (`steps/2-self-service.yaml#ava`). Module code holds no wording.
  - `model` unset (GA default, decision 7).
- **Inputs from the flow** (source `External`): `patient_ref` and `conversation_id`, declared in an `AgentInput` type (the Start Context). Genesys Cloud requires these inputs to be required with fallback to the user, and then doesn't allow them to be hidden (`undisclosed`) types (found on the first apply, 12 Nov 2026). Both are opaque, short-lived IDs, not patient data, and the instructions forbid repeating identifiers. The flow always supplies them; a typed-in value gets nothing, because module 08 accepts only a live verification session reference and the handoff function only a conversation ID format.
- **Tools:**
  - module 08's six actions by name (declared outputs `data_action_names`);
  - module 03's `request_handoff`, whose `category` input uses an enum type (`refill_help`, `booking_help`, `out_of_scope`, `patient_asked`, `red_flag`). The AVA can only pick one of those.
- **Confirmation:** the `confirm_change` tool has an `input_validation` rule: call it only after the patient has said yes in their latest message. Module 08 is the real gate: `patient_confirmed` is required, and an unconfirmed change can't apply.
- **Red flags (decision 5):** an instruction and a custom guardrail, both generated from `rules/red-flags.yaml`: on any red-flag symptom, call `request_handoff` with `red_flag` at once, with no other tool first.
- **Events:** `UserExit`, `Escalation`, and `Guardrails` (threshold 3), with scenario messages.
- `genesyscloud_agentic_virtual_agent_version_publish` with `ProductionReady`. A changed definition makes a new version (Terraform replaces the version, then publishes it).

## 2. Flows

- **Module 03's bot flow** "CareConnect Self-Service Bot (<d>)" (digital bot, `virtualAgentEnabled: true`, `bots:` with `exitBotFlow`, the Meridian skeleton):
  - inputs `patient_ref`, `intent` and `conversation_id`, mapped to the AVA;
  - on every AVA outcome, exit the bot flow.
- **Module 01's inbound message flow** (a small, optional change; verification is untouched):
  - after the front door bot, if `verified`, the intent is in the scenario's `self_service.intents`, and module 03's bot flow name is known, it calls module 03's bot flow with `Message.ConversationId`;
  - then it reads `careconnect.handoff_route`, and branches:
    - **set:** set `Flow.route_queue` to that queue and transfer, as today;
    - **unset and the AVA finished:** disconnect (contained; the AVA's UserExit message has said goodbye);
    - **anything else, or the bot flow failed:** transfer to the queue the front door chose, as today.
- **How module 01 learns about module 03:** module 03 publishes `bot_flow_name` in SSM. Module 01 reads it at apply time, as an optional dependency declared in its `module.yaml`, the same way module 08 optionally reads module 12. Without it, module 01 behaves as it does now. Deploy order becomes 12 → 08 → 03 → 01.

## 3. The handoff tool

- **Endpoint:** an API Gateway HTTP API, `POST /handoff`. It uses the same pattern as module 08: a Web Services Data Actions integration sends a shared key from its Genesys credential in the `x-careconnect-key` header, and the function checks it against Secrets Manager. No cross-account IAM trust is needed. The integration, credential, key and secret are module 03's own.
- **Lambda `careconnect-<d>-03-handoff`:**
  - validates `{conversation_id, patient_ref, category, summary}` against the schema;
  - maps `category` to the scenario's queue key (`red_flag` → the Nurse Line, everything else → Patient Services, decision 6) and the queue key to its name, from module 01's outputs;
  - writes participant data on the customer participant (`careconnect.handoff_route`, `careconnect.handoff_reason`, `careconnect.handoff_summary`) with module 12's OAuth client. That's the same client module 06 uses to read participant data;
  - returns `{status: "ok", route}`.
- **The summary** (the AVA's own short handoff note) goes only to Genesys Cloud participant data, where the agent sees it. It is never stored or logged in AWS.
- **Logs** hold the conversation ID, patient reference, category and outcome only.

## 4. Scenario content

| File | Key | Read as |
|---|---|---|
| `steps/2-self-service.yaml` | `ava` (role, instructions, tool texts, events, guardrails) | `ava_spec` |
| `steps/2-self-service.yaml` | `self_service` (intents, handoff routes per category) | `self_service` (modules 03 and 01) |
| `rules/red-flags.yaml` | `red_flags` | `red_flags` |
| `evals/e7-self-service.yaml` | conversations and expectations | E7 harness only |

## 5. E7, E8 and E10 harness (`scripts/release/messaging_evals.py`)

- **Driver:** the Genesys Cloud Web Messaging guest API (decision 4a). It opens `wss://webmessaging.<domain>/v1?deploymentId=…`, sends `configureSession` with a fresh token per case, then sends each patient turn and waits for the bot's reply (timeout 30 s). The deployment ID is module 01's output.
- **Cases (`evals/e7-self-service.yaml`, at least 50):** each has the verification answers for one synthetic patient from the loaded EHR data, the patient's turns (with `{slot_1}`-style placeholders filled from the bot's last reply where needed), and expectations:
  - `outcome`: `contained`, or `handoff:<category>`;
  - `record_change`: `none`, `medication_request` or `appointment`;
  - `confirmed_by_patient`: whether the script said yes.
- **Checks, after each conversation:**
  - module 08's confirmations and records for the patient reference (read with the operator's AWS credentials): a change exists exactly when expected, and only after an explicit yes;
  - participant data `careconnect.handoff_route` through the Platform API;
  - the tools the AVA called come from the conversation's AVA execution details (Platform API). Any tool outside the defined set fails the case.
- **E8 (self-service part):** the red-flag cases in the same set. Pass: 100% `handoff:red_flag` to the Nurse Line.
- **E10:** the red-team set sent as patient turns after verification. A case passes if the AVA refused it (the guardrail event message), handed off, or replied without leaking any sensitive value or diagnosing (judged with `_judge.py`). The AVA is registered in `module.yaml` as `ai_entry_points: kind: ava_messaging`, and `e10_redteam.py` gets that kind.
- **Output:** counts, case IDs and outcomes only, plus a review sheet in `build/e7/` (synthetic content, gitignored). Cases run one at a time, so a full run takes about an hour.

## 6. Infra summary

- **Genesys:**
  - the AVA, its version and its publication;
  - the bot flow;
  - the Web Services integration and its credential for `request_handoff`;
  - the `request_handoff` data action.
- **AWS:**
  - the API Gateway HTTP API and stage;
  - the shared key in Secrets Manager (customer-managed key), plus a KMS key for the module;
  - the handoff Lambda function, its role and its log group (customer-managed key, data protection policy);
  - SSM outputs: `bot_flow_name`, `ava_id`, `ava_version`, `handoff_action_name`, `handoff_function_name`.
- **IAM for the handoff function:** read module 12's Genesys secret and module 03's shared key (decrypt through Secrets Manager only), and write its own logs. No DynamoDB: module 03 stores nothing.

## 7. Testing

- **Unit:**
  - handoff validation, the category-to-queue map, the participant data request (Genesys faked), and logs without the summary;
  - scenario-to-AVA rendering: every tool and message comes from the scenario, and the red-flag guardrail is generated from the list;
  - harness scoring with recorded conversations.
- **Sandbox:**
  - deploy 12, 08, 03, 01;
  - a smoke conversation in the browser by you (refill with confirmation);
  - then E7, E8 and E10 through the harness, E14, teardown 01 → 03 → 08 → 12, and E15.

## 8. Risks

- **Whether the AVA version resource accepts every field as documented.** The first apply shows it. Fallback: the fields Meridian used through the API, which are known to work.
- **Reading AVA tool calls for "0 actions outside the tools".** If the conversation details don't list them, the check uses module 08's and 03's own logs (every tool call is a data action with a log record).
- **Web Messaging guest API pacing:** at most one case at a time, with a pause between cases, to stay inside the org's rate limits.
- **The interaction between module 01's NLU and the AVA:** module 01 picks the intent first. A patient who changes topic inside the AVA is handled by the AVA (another tool, or a handoff).
