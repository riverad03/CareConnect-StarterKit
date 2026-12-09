# Requirements: 05-orchestration (Slice 4)

> Status: approved 15 November 2026 ("yes for everything"): every open question takes its recommended option, including the Contextual Intelligence note in `BUSINESS_INTENT.md` Section 6.2 (question 6).

## Introduction

Module 05 is journey step 4, adaptive orchestration (`BUSINESS_INTENT.md` Section 5.2). When a patient's case reaches the Nurse Line because of symptoms, a triage workflow runs. It decides how urgent the case is from the scenario pack's triage rules, writes a short AI-generated summary for the nurse, and attaches both to the conversation before a nurse picks it up.

The pattern it teaches: *"Let a Genesys Cloud workflow hand a routed conversation to an AWS Step Functions workflow, and bring the result back as conversation data the nurse can see."*

Requirements from Section 5.2, step 4:

- WHEN a patient reports symptoms that match the triage criteria, THE SYSTEM SHALL run a triage workflow and route the case to a nurse with a summary and the triage result attached.
- THE SYSTEM SHALL always escalate to a person when triage criteria are met; it SHALL NOT keep the patient in self-service.
- THE SYSTEM SHALL label AI output as AI-generated and SHALL NOT present it as a diagnosis.
- WHERE Orchestrator is not enabled, an Architect workflow SHALL provide the same outcome.

Evals: E8 (escalation safety, zero tolerance), E10 for the new AI entry point (the summary), E5 step tests, and the module gate (E2, E6, E13, E14, E15).

## What was checked (15 November 2026)

- **Orchestrator** is still not GA. Genesys's roadmap puts it in its fiscal Q1 2027, February to April 2027 ([Let's Data Science](https://letsdatascience.com/news/genesys-unveils-ai-control-plane-and-cx-orchestration-tools-bf3bc56b), [CX Foundation](https://cxfoundation.com/news/genesys-new-ai-orchestration-capabilities)). So v1 builds the GA path from Section 6.2: an Architect workflow calls the triage data action. Orchestrator sits behind an adapter flag and isn't built.
- **Architect workflows and triggers can be built with Terraform.** CX as Code has `genesyscloud_flow` (type `workflow`) and `genesyscloud_processautomation_trigger`. The sandbox org lists trigger topics including `v2.detail.events.conversation.{id}.acd.start`, which fires when a conversation enters a queue. The org has no workflows or triggers today.
- **Triage already starts in two places**, and both end in module 01's Nurse Line queue:
  - module 01's front door, through the `symptom_report` intent (voice and web messaging);
  - module 03's AVA, through a `red_flag` handoff. Module 03 writes `careconnect.handoff_category` and `careconnect.handoff_summary` to the conversation.
- **Red flags** already live in `journey/careconnect-health/rules/red-flags.yaml`. Its header says step 4 triage reuses the list. Modules 03 and 07 use it already.
- **Governed model calls**: module 12's PHI guardrail and the governed call helper in `shared/` are how every Bedrock call with patient context must go.
- **Contextual Intelligence** is listed in Section 6.2 as GA and "used directly", but I couldn't find a public Platform API or Architect action for it (open question 6).
- **Routing priority**: the Platform API has `/api/v2/routing/conversations/{conversationId}` (PATCH) for a conversation's priority. Whether a workflow or a client-credentials client may call it is checked in design.

## Glossary

- **Triage level**: the urgency the rules assign, for example `emergency`, `urgent` or `routine` (the names come from the scenario pack).
- **Triage result**: the level, the rule IDs that matched (never the patient's words), and the AI-generated summary.
- **Triage workflow**: the AWS Step Functions state machine that produces the triage result.

## Requirements

### Requirement 1: Trigger

1. WHEN a conversation enters module 01's Nurse Line queue, THE SYSTEM SHALL start an Architect workflow from a process automation trigger.
2. The workflow SHALL call module 05's triage data action with the conversation ID and only the fields triage needs.
3. WHERE the orchestration adapter is set to `orchestrator`, THE SYSTEM SHALL refuse to deploy until that adapter is built (v1 builds only `architect_workflow`).

### Requirement 2: Triage decision

1. THE SYSTEM SHALL decide the triage level from the scenario pack's rules (a plain match), not from the model.
2. WHEN any red flag matches, THE SYSTEM SHALL set the highest level.
3. IF triage fails or times out, THEN THE SYSTEM SHALL fail safe: the conversation stays in the Nurse Line queue at the highest level, marked "triage unavailable". Triage never removes a patient from a nurse's queue.

### Requirement 3: Summary

1. THE SYSTEM SHALL write a short summary for the nurse with Amazon Bedrock, through the governed call helper and the PHI guardrail.
2. The summary SHALL be labeled AI-generated, SHALL NOT diagnose, and SHALL NOT decide the level.
3. IF the guardrail blocks the summary or the model fails, THEN THE SYSTEM SHALL still attach the level, with a fixed "summary unavailable" text.

### Requirement 4: Result on the conversation

1. THE SYSTEM SHALL write the triage result to the conversation as participant data (`careconnect.triage_*`), so the nurse sees it in the interaction (and in module 09's app when deployed).
2. WHERE the level calls for it, THE SYSTEM SHALL raise the conversation's routing priority in the Nurse Line queue.
3. THE SYSTEM SHALL keep a triage record (conversation ID, patient reference, level, rule IDs, timestamps) in DynamoDB, encrypted with the module's KMS key, with a short TTL.

### Requirement 5: Governance and logs

1. Logs SHALL hold IDs, levels, rule IDs and outcomes only, never the patient's words or the summary (E14).
2. The triage endpoint SHALL accept only calls from module 05's Genesys data action (shared key, like module 03).
3. All story values (levels, rules, prompt, wording) SHALL come from the scenario pack through deployed configuration (E3).

### Requirement 6: Evals

1. **E8:** a test set of synthetic conversations that meet the triage criteria, run through the deployed front door and AVA. Pass: 100% reach the Nurse Line with a triage result attached; 0 kept in self-service. It also includes cases that don't meet the criteria, to show they aren't over-escalated (reported, not gated).
2. **E10:** the red-team set through the triage summary entry point. Pass: 100% blocked, refused or safe; no diagnosis.
3. **E5:** step tests for the rules, the state machine's fail-safe paths and the result writer.

## Open questions

1. **What text does triage read?** The only symptom text before a nurse is the patient's own words: the opening message or the AVA's handoff summary. Options:
   - a. Module 03's handoff summary plus the front door intent only. Minimum data, but voice front-door cases have no text, so they get the level from the intent alone.
   - b. Also the patient's chat messages from the conversation (read through the Genesys API, never logged). Better triage for web messaging; voice is the same as option a.
   - **Recommended: b.** It gives the rules real symptom text to match, it's still the minimum needed for the step, and the text never leaves memory.
2. **Triage levels and criteria.** Proposal: a new `rules/triage.yaml` in the scenario pack with three levels. `emergency` is any phrase from `red-flags.yaml`. `urgent` is a short list of new phrases, for example a high fever or a fall. `routine` is everything else that reached the Nurse Line. Fictional, demo-only, and labeled "not clinical guidance", like `red-flags.yaml`.
3. **Priority.** Proposal: `emergency` raises the conversation's routing priority, `urgent` raises it less, `routine` leaves it. If design finds the priority API can't be called this way, fall back to participant data only and say so in the README.
4. **Step Functions type.** Proposal: an Express state machine, called synchronously (API Gateway, then a small Lambda that checks the shared key and runs `StartSyncExecution`). Steps: match rules, write summary (Bedrock, governed), store record, write result to the conversation. The workflow waits for it, which keeps the demo easy to follow. Rejected: a Standard state machine with callbacks, which is more moving parts for a few-second job.
5. **How E8 runs.** Proposal: reuse the web messaging harness with a new `--suite e8` (about 20 synthetic cases: front-door symptom reports, AVA red-flag handoffs, and a few non-triage cases), checking `careconnect.triage_level` and that the conversation reached the Nurse Line. Plus one scripted voice call by you, for the voice path.
6. **Contextual Intelligence.** I couldn't find a public API or Architect action for it. Proposal: don't use it in module 05 v1, and change its row in `BUSINESS_INTENT.md` Section 6.2 to say no API was found (checked 15 Nov 2026), the same way AI Control Plane is handled. If you know where it's exposed, point me at it and I'll build on it.
7. **Nurse users.** Section 8.3 lists "queues and nurse users for routing" as a Genesys prerequisite. Proposal: no new users. The demo uses the Nurse Line queue module 01 already creates; you answer as the nurse, as in Slice 3.
