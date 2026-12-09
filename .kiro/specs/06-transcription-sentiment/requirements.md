# Requirements: 06-transcription-sentiment (Slice 3)

> Status: approved 29 October 2026 ("yes to all"): every open question takes its recommended option.

## Introduction

Module 06 is the listening half of journey step 5, real-time listen and assist (`BUSINESS_INTENT.md` Section 5.2). While a nurse is on a call, Genesys Cloud transcribes it and publishes each utterance through the Amazon EventBridge integration (`v2.conversations.{id}.transcription`). Module 06 receives those events in AWS. It scores the patient's sentiment with Amazon Comprehend, finds clinical entities (medications, symptoms, conditions) with Amazon Comprehend Medical, and publishes the results for module 07 (assist and summary) and module 09 (the nurse's workspace).

The pattern it teaches: *"Let Genesys Cloud transcribe the call, stream the transcript to your AWS account as events, and enrich it there with AWS AI services."*

This replaces the AudioHook design (v0.5 decision, verified with a sandbox call on 29 October 2026): Genesys sends both speakers, final utterances only, 0.2–1.7 s from Genesys to AWS.

## What the spike showed (29 October 2026)

- **Event shape:** one event per utterance:
  - `transcripts[]` with `channel` (`EXTERNAL` = patient, `INTERNAL` = nurse), `isFinal`, `alternatives[].transcript`, `confidence`, `offsetMs`, `durationMs` and word timings;
  - `status` events with `SESSION_ONGOING` at the start and `SESSION_ENDED` at the end.
- **No sentiment:** the stream carries none (the org's speech and text analytics isn't licensed for it here), so sentiment is computed in AWS.
- **Prerequisites:**
  - transcription only happens when the org setting is "based on queue or flow" with low latency on;
  - the queue has transcription enabled;
  - **call recording is on** for the trunk (now on in the sandbox org).

## Glossary

- **Utterance:** one final transcript segment from one channel.
- **Insight:** what module 06 derives from an utterance: sentiment (label and score, patient utterances only) and clinical entities (category, type, and the matched text span).
- **Call session:** the time between `SESSION_ONGOING` and `SESSION_ENDED` for one conversation.

## Requirements

### Requirement 1: Receive transcription events

**User story:** As a builder, I want live transcripts in my AWS account without running an audio server.

1. THE module SHALL create its own Genesys Cloud Amazon EventBridge integration subscribed only to `v2.conversations.{id}.transcription`, and the matching partner event bus.
2. THE rule SHALL pass only final utterances and session status events to the module's function.
3. THE module SHALL process only conversations on the CareConnect queues (open question 2 says how).
4. WHEN an event is delivered more than once, THE module SHALL process the utterance once (dedupe on conversation ID and utterance ID).

### Requirement 2: Sentiment and clinical entities

**User story:** As a nurse, I want to see how the patient is feeling and which medications and symptoms came up, as the call happens.

1. FOR each patient (`EXTERNAL`) utterance, THE module SHALL get sentiment from Amazon Comprehend and keep a rolling sentiment for the call.
2. FOR each utterance (both channels), THE module SHALL detect clinical entities with Amazon Comprehend Medical (`DetectEntitiesV2`): medications, medical conditions and symptoms, with confidence.
3. THE module SHALL publish an `UtteranceAnalyzed` event per utterance and a `CallEnded` event at `SESSION_ENDED`, on its own CareConnect bus, for modules 07 and 09 (contract in `schemas/`; open question 4 decides what they carry).
4. Insights SHALL reach the bus within 3 s of the utterance arriving in AWS (part of E12's 3 s assist target, measured end to end with module 07).
5. Entity detection SHALL be labeled as automated and SHALL NOT be presented as a diagnosis.

### Requirement 3: Transcript storage

1. THE module SHALL keep each call's utterances only as long as modules 07 and 09 need them (open question 3), encrypted with a customer-managed key, and delete them afterwards (DynamoDB TTL).
2. THE module SHALL NOT log transcript text, entity text or any patient field. Logs hold conversation IDs, utterance IDs, counts, scores and outcomes (E14).
3. Only the module's function and declared consumers (modules 07 and 09, through deployed outputs) SHALL be able to read stored transcripts.

### Requirement 4: Prerequisites and safety

1. THE module SHALL check at deploy time that the org's transcription setting allows queue-level transcription, and SHALL fail the plan with instructions if it doesn't. It SHALL NOT change org-wide settings (open question 1).
2. THE README SHALL state the Genesys prerequisites: voice transcription with low latency, transcription on the queue, call recording on the trunk, and the licensing they need.
3. THE README SHALL state that Comprehend Medical and Comprehend process the transcript in the deployment's Region, and that with real data this needs a BAA and the user's own compliance review. CareConnect makes no compliance claim.

### Requirement 5: Cost and teardown

1. Idle cost SHALL be near zero: no always-on compute; Comprehend and Comprehend Medical are billed per request.
2. Teardown SHALL remove the integration, buses, rules, functions, table and key (E15).
3. THE README Cost section SHALL give the per-call cost of Comprehend Medical and Comprehend for a typical 5-minute call.

### Requirement 6: Evals

1. Module gate: E2, E6, E13, E14, E15.
2. E5 step 5 (transcript part): a scripted call produces analyzed utterances for both speakers, a patient sentiment, at least one medication entity when one is spoken, and a `CallEnded` event.
3. E12 (part): time from utterance in AWS to `UtteranceAnalyzed` on the bus, p95 ≤ 1 s (proposed; the remaining 2 s are module 07's).

## Decisions (29 October 2026)

1. Module 06 checks the org transcription setting and never changes it. Module 01 gets `enable_transcription` for its queues.
2. Process only CareConnect conversations: drop any conversation without `careconnect.*` participant data (cached per conversation).
3. Keep transcripts 24 hours (DynamoDB TTL, customer-managed key).
4. Events carry IDs, sentiment and entity categories. Text stays in module 06's table, which consumers read through declared outputs.
5. Module 01 gets a minimal voice entry: the borrowed Existing Route number, a greeting, then transfer to the Nurse Line. It's moved at deploy and restored at teardown.
6. No module 06 test page; the visual comes with module 09.

## Open questions (as asked)

1. **Org and queue transcription settings.** Transcription needs an org-wide setting ("based on queue or flow", low latency) and a per-queue flag. Proposal:
   - module 06 *checks* the org setting and fails with instructions, and never changes it, since the setting is shared by every queue in the org;
   - the per-queue flag goes on module 01's CareConnect queues through a new module 01 variable, `enable_transcription`, set from the parameters file.
   The sandbox org setting is currently back to Disabled, so you or I would switch it on once (an org-level change).
2. **Which calls get processed.** Transcription events don't carry the queue. Options:
   - **a. (recommended)** Rely on transcription being enabled only on CareConnect queues. Any transcribed call in the org reaches the function, which drops conversations without `careconnect.*` participant data (one Platform API call, cached per conversation).
   - **b.** Process everything that arrives. Simpler, but other teams' transcribed calls would be analyzed too.
3. **How long transcripts are kept in AWS.** Module 07 needs the whole call for the summary at `SESSION_ENDED`, and module 09 needs the live transcript during the call. Proposal: 24 hours, then DynamoDB TTL deletes them. Alternatives: delete right after module 07's summary, or 7 days for demo replays.
4. **What the events carry.** Options:
   - **a. (recommended)** Events carry IDs, the sentiment and entity categories only. The text stays in module 06's table, which modules 07 and 09 read through declared outputs. Transcript text then never sits on an event bus, which can't use a customer-managed key for partner and default buses.
   - **b.** Events carry the utterance text too. Simpler consumers, but the text travels through EventBridge.
5. **How calls reach the nurse in the demo.** Step 5 is a phone call to the nurse line. Options:
   - **a. (recommended)** Module 01 gains a minimal voice entry for Slice 3: the Existing Route number (moved at deploy, restored at teardown) goes to a short inbound call flow that says a greeting and transfers to **CareConnect Nurse Line**. Voice verification with a bot is deferred to the agentic slice.
   - **b.** Module 06 creates its own test call route and flow, independent of module 01.
6. **Delivery to the nurse's screen.** Module 09 (the Client App) shows the transcript and insights. Until 09 exists, should module 06 include a small read-only test page that shows a call's analyzed utterances live (like module 10's inbox)? Proposal: no. Its sandbox test checks the events and the table, and the visual comes with module 09.
