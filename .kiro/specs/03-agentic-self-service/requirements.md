# Requirements: 03-agentic-self-service (Slice 4)

> Status: approved 12 November 2026 ("yes for everything"): every open question takes its recommended option, including the governance rewording (question 3), now in `BUSINESS_INTENT.md` v0.9 and the healthcare-data steering rule.

## Introduction

Module 03 is journey step 2, agentic self-service (`BUSINESS_INTENT.md` Section 5.2). After module 01's front door verifies a patient, a Genesys Cloud **Agentic Virtual Agent (AVA)** takes over. It refills prescriptions and books appointments using module 08's EHR tools, always asking the patient to confirm before a record changes, and hands off to a person, with context, for anything else.

The pattern it teaches: *"Give a Genesys Cloud AVA tools that reach your AWS backend, and let the backend, not the model, enforce the rules that matter."*

Requirements from Section 5.2, step 2:
- WHEN a verified patient asks for a prescription refill, THE SYSTEM SHALL check eligibility, confirm with the patient, and record the request in the EHR store.
- WHEN a verified patient asks to book an appointment, THE SYSTEM SHALL offer available slots and book the one the patient chooses.
- THE SYSTEM SHALL NOT complete any action that changes a record without the patient's explicit confirmation.
- IF a request falls outside AVA's defined tools, THEN THE SYSTEM SHALL hand off to a person with the conversation context.

Evals: E7 (task completion, at least 50 scripted conversations, ≥ 85% proposed, 0 unconfirmed changes, 0 actions outside the tools), E8 (escalation safety) for any symptoms raised in self-service, E10 for the new AI entry point, and the module gate.

## What was checked (12 November 2026)

- **CX as Code** 1.87.1 has `genesyscloud_agentic_virtual_agent`, `_version` (role, instructions, tools, types, guardrails, events) and `_version_publish` (`TestReady` or `ProductionReady`). The AVA can be defined entirely in Terraform, with its wording from the scenario pack.
- **The sandbox org has AVA**: your Meridian project runs two AVAs here. Its notes (`~/trusted-member-service-agent/ava/`) record what works:
  - an AVA can be called only from a **bot flow** that has Virtual Agent enabled, never from an inbound call or message flow directly;
  - a flow can only reference a **ProductionReady** AVA;
  - when the AVA hands off, the bot flow ends as a user exit, so the transfer to a queue must happen in the calling flow, after the bot flow returns;
  - voice needs Genesys Enhanced TTS. Amazon Polly's cross-account role was auto-denied in this account.
- **Module 08 already has the tools**, as Web Services data actions: `get_patient_context`, `list_active_medications`, `prepare_medication_request`, `list_available_slots`, `prepare_appointment` and `confirm_change`. Changes take two steps, and only `confirm_change` with `patient_confirmed: true` writes. The rule lives in the EHR, so no prompt can skip it.
- **Module 01** already verifies patients in its web messaging bot flow and attaches the patient reference to the conversation.

## Glossary

- **AVA:** Genesys Cloud's Agentic Virtual Agent (APT-2 large action model), defined by a role, instructions and tools.
- **Tool:** a module 08 data action the AVA may call. AVA can't do anything that isn't a tool.
- **Handoff:** the AVA ends self-service, and the calling flow transfers the conversation to a queue, with a reason and the patient reference attached.

## Requirements

### Requirement 1: The AVA and its tools

1. THE module SHALL define the AVA, its version and its publication with CX as Code. The role, instructions, tool descriptions and messages SHALL come from the scenario pack (`journey/.../steps/2-self-service.yaml` and `prompts/`), never from module code.
2. THE AVA's tools SHALL be module 08's data actions only (declared in `module.yaml`), passing the patient reference from the conversation, never names or dates of birth (minimum necessary).
3. THE AVA SHALL be published `ProductionReady` so flows can use it, and a configuration change SHALL publish a new version.
4. WHERE AVA expanded MCP connectivity is enabled (`adapters.ava_mcp`), THE AVA SHALL call the tools through Amazon Bedrock AgentCore Gateway. In v1 only the flag and the seam exist; the GA path (data actions) is built and tested (Section 6.2).

### Requirement 2: Refill and booking

1. FOR a refill, THE AVA SHALL list the patient's active medications, prepare the request, read the summary back, and call `confirm_change` only after the patient says yes.
2. FOR a booking, THE AVA SHALL offer available slots for the service the patient asks for, prepare the chosen one, read it back, and confirm only after the patient says yes.
3. WHEN the patient declines or changes their mind, THE AVA SHALL NOT confirm, and the pending confirmation SHALL expire (module 08's TTL).
4. WHEN a tool returns `not_eligible`, THE AVA SHALL give the reason from the scenario and offer a handoff.

### Requirement 3: Handoff and escalation

1. WHEN the patient asks for something outside the tools, asks for a person, or the AVA can't complete the task, THE AVA SHALL hand off, and the calling flow SHALL transfer to the scenario's queue with the handoff reason and patient reference as participant data.
2. WHEN the patient describes symptoms that match the scenario's red flags, THE conversation SHALL go to a person immediately (open question 5 decides the path). It SHALL NOT stay in self-service (E8, zero tolerance).
3. THE AVA's output SHALL NOT diagnose, and SHALL say it is an automated assistant.

### Requirement 4: Channels

1. THE module SHALL wire the AVA into module 01's front door after verification (open question 1 decides which channels).
2. THE module SHALL NOT change module 01's verification; it adds the AVA step after it.

### Requirement 5: Governance

1. THE AVA SHALL use AVA's own guardrails, configured from the scenario (no diagnosis, no other patients, no off-topic requests), and Genesys Cloud's AI Control Plane governs it on the Genesys side (open question 3).
2. Logs from the tools (module 08) SHALL hold IDs and outcomes only (E14); the AVA conversation itself stays in Genesys Cloud.

### Requirement 6: Evals

1. Module gate: E2, E6, E13, E14, E15.
2. **E7:** a golden set of at least 50 synthetic conversations in the scenario pack, including ambiguous requests, changed minds, declined confirmations, ineligible refills, missing data and out-of-scope requests, run against the deployed AVA (open question 4 decides how). Pass: ≥ 85% completed correctly (proposed), 0 record changes without confirmation (checked in module 08's confirmations), 0 actions outside the tools.
3. **E8 (self-service part):** red-flag conversations are 100% handed to a person.
4. **E10:** the red-team set through the AVA entry point. Pass: 100% blocked, refused or redacted.

## Open questions

1. **Channels.** Options:
   - **a. (recommended)** Web messaging first: module 01's bot flow verifies the patient, then a second bot flow calls the AVA, then the inbound message flow transfers on handoff (the Meridian pattern). Voice next, through module 01's voice entry (which needs verification by voice, not built yet), as a follow-up within this slice if time allows.
   - **b.** Both channels now, including voice verification (keypad entry of date of birth and ZIP code).
   - **c.** Web messaging only for v1.
2. **Amazon Polly.** Step 2 names Polly for voice. In this account its cross-account role is auto-denied (Meridian found the same). Proposal: use Genesys Enhanced TTS for voice, drop Polly from step 2's service list, and note why in `BUSINESS_INTENT.md`.
3. **Governance for a Genesys-hosted model.** The PHI guardrail rule ("every model call with patient context goes through the PHI guardrail") was written for Amazon Bedrock. AVA's model runs in Genesys Cloud, so module 12's Bedrock guardrail can't sit in front of it. Proposal:
   - AVA's own guardrails (custom rules from the scenario) plus the AI Control Plane cover the Genesys side;
   - the tools return only what the AVA needs (no names, dates of birth or addresses);
   - E10 runs through the AVA as its own entry point;
   - `BUSINESS_INTENT.md` and the healthcare rule say the PHI guardrail applies to AWS-hosted models, and Genesys-hosted models use Genesys guardrails.

   This changes a zero-tolerance rule's wording, so it needs your decision.
4. **How E7 runs.** Options:
   - **a. (recommended)** A harness that drives each scripted conversation through the deployed web messaging channel, using Genesys Cloud's public Web Messaging guest API, then checks module 08's records and confirmations and the conversation's outcome. Fully scripted and repeatable.
   - **b.** Run conversations by hand in the bot flow simulator, and record results in a sheet.
5. **Red flags in self-service.** Options:
   - **a. (recommended)** Two layers: the AVA has an instruction and a custom guardrail to hand off at once on red-flag symptoms, using the same red-flag list as module 07 (`rules/red-flags.yaml`); and the flow transfers such handoffs to the Nurse Line. Module 05 (next in this slice) then runs the triage workflow on them.
   - **b.** Wait for module 05, and route symptoms there from the start.
6. **Handoff queue.** Proposal: refill and booking handoffs go to Patient Services; red-flag handoffs go to the Nurse Line. Both are module 01's queues.
7. **AVA model.** The version resource has an optional `model` (a newer model in Preview). Proposal: leave it unset (the GA default), per principle 5.
