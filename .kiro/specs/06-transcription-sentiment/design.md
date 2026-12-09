# Design: 06-transcription-sentiment (Slice 3)

> Status: approved 29 October 2026. Entity confidence threshold 0.6 to start; English only in v1.

## Overview

```
Genesys Cloud call (Nurse Line queue, transcription on)
  └─ voice transcription ─▶ EventBridge integration (topic v2.conversations.{id}.transcription)
                              └─▶ partner bus ─▶ rule (final utterances + session status)
                                                   └─▶ λ analyzer ──┬─ Comprehend DetectSentiment   (patient utterances)
                                                                    ├─ Comprehend Medical DetectEntitiesV2 (both)
                                                                    ├─ DynamoDB transcript table (text + insights, 24 h, CMK)
                                                                    └─ CareConnect insights bus: UtteranceAnalyzed, CallEnded (IDs + scores only)
                                                                         └─▶ modules 07 and 09 (Slice 3)
```

One function, `analyzer`, handles both kinds of event:

| Event | Does |
|---|---|
| Final utterance (`transcripts[].isFinal = true`) | Filters to CareConnect conversations. Dedupes. Runs Comprehend (patient only) and Comprehend Medical in parallel. Stores the utterance and insights. Publishes `UtteranceAnalyzed`. |
| `status.status = SESSION_ENDED` | Publishes `CallEnded` with the utterance count and the call's sentiment summary |
| `SESSION_ONGOING` | Records the call's start (for the rolling sentiment and the test) |

## Key decisions

### 1. Genesys side

- **Integration:** module 06's own Amazon EventBridge integration, subscribed only to `v2.conversations.{id}.transcription`, with partner source suffix `careconnect-<deployment>-06-transcripts`. It follows the pattern module 02 uses for after-call work, and stays separate so either module can be deployed alone.
- **Org setting check:** a `terraform_data` with a `local-exec` that runs `src/transcription/check_org.py`, using the standard library and the `GENESYSCLOUD_*` variables. It reads `GET /api/v2/routing/settings/transcription`. It fails the plan unless `transcription` is `EnabledQueueFlow` or `EnabledGlobally` and `lowLatencyTranscriptionEnabled` is true, and it prints the UI path to change it. It never writes.
- **Queue flag (module 01):**
  - a new variable `enable_transcription` (parameters file: `frontdoor.enable_transcription`, default false) sets `enable_transcription` on the CareConnect queues;
  - module 06's README tells you to set it;
  - the sandbox test checks the queue.

### 2. Which calls are processed

Transcription events carry the conversation ID but not the queue. On the first utterance of a conversation, the analyzer reads its participant data once (`careconnect.journey_step`, set by module 01) and caches the answer as `CONV#<id>` / `META` (24 h TTL). Calls without CareConnect data are dropped with outcome `not_careconnect`, and no Comprehend call is made for them.

A "yes" is cached for the call's life. A "no" is rechecked after 5 seconds (`recheck_at`), because the sandbox showed transcription starting on the IVR leg, about 2.5 s into the call and before the flow had set the marker (the first sandbox call, 2026-10-30, was dropped whole for this reason). A 30-second recheck, tried on the second call, still lost the nurse's opening lines. Utterances dropped before the recheck are lost; with 5 s that is the greeting. For other teams' calls the cost is at most one conversation lookup per 5 seconds of transcription.

### 3. Analysis

- **Sentiment:** `comprehend:DetectSentiment` on `EXTERNAL` (patient) utterances only, in English. The call keeps a rolling score with atomic `ADD`s on the `CALL#<id>` item: sums of the positive, negative, neutral and mixed scores plus a count. Concurrent invocations can't lose updates, and the average is computed when it's read.
- **Clinical entities:** `comprehendmedical:DetectEntitiesV2` on both channels.
  - It keeps the categories `MEDICATION`, `MEDICAL_CONDITION` (with the `SYMPTOM` / `SIGN` / `DIAGNOSIS` traits) and `TEST_TREATMENT_PROCEDURE`.
  - It drops everything else, notably `PROTECTED_HEALTH_INFORMATION`: names, dates and addresses are never stored as entities.
  - Results below confidence 0.6 are discarded.
- **Parallel calls:** both services are called at the same time (two threads). The budget is p95 ≤ 1 s from the event arriving to `UtteranceAnalyzed`.
- **Limits:** Comprehend accepts up to 5,000 bytes per request, and Comprehend Medical up to 20,000. Utterances are far shorter. Longer text is truncated, and the item is flagged `truncated`.

### 4. Storage

Table `careconnect-<deployment>-06-transcripts`, with on-demand capacity, the module's own KMS key, and TTL on `expires_at` (24 h):

```
pk = CALL#<conversation_id>   sk = META                    started_at, ended_at, utterances (count), sentiment sums
pk = CALL#<conversation_id>   sk = UTT#<offset_ms:010d>#<utterance_id>
                                                           channel, text, confidence, sentiment, entities[], truncated
pk = CONV#<conversation_id>   sk = META                    careconnect (bool)
```

- **Order and dedupe:** the sort key orders utterances by time in the call. Dedupe is a conditional put on that key.
- **Consumers:** modules 07 and 09 read with `Query pk = CALL#<id>`. They get the table ARN and the KMS key ARN from module 06's outputs.

### 5. Events on the insights bus

The bus is `careconnect-<deployment>-06-insights`, a custom bus. It has no customer-managed key, like module 02's follow-up bus: its events carry IDs and scores only, and a key would add a key policy for EventBridge and every consumer without protecting any patient data (changed during build). Events carry no text:

- **`UtteranceAnalyzed`:**
  - `conversation_id`, `utterance_id`, `channel` (`patient` | `nurse`), `offset_ms`;
  - `sentiment` (label and score, patient only);
  - `entity_counts` by category;
  - `call_sentiment` (rolling label).
- **`CallEnded`:** `conversation_id`, `utterances`, `call_sentiment`, `ended_at`.

The contracts are in `schemas/`, with examples. Delivery is at least once, so consumers dedupe on `conversation_id` + `utterance_id`.

`CallEnded` reports the totals at the moment the end status arrives. Genesys delivers the last utterances and the end status in separate events that the analyzer can process concurrently, so a final utterance can land after `CallEnded`. In the sandbox (2026-10-30), the patient's only scored utterance landed in the same second as `CallEnded`, and the event carried 3 utterances and no call sentiment while the table ended at 4. Consumers that need the whole call (module 07's summary) read the transcript table a few seconds after `CallEnded` instead of trusting its totals.

### 6. Security

- **Analyzer role:**
  - the table (its own keys) and the KMS key via DynamoDB;
  - `comprehend:DetectSentiment` and `comprehendmedical:DetectEntitiesV2` (neither supports resource-level permissions, so `Resource: "*"` with a Checkov skip and the reason);
  - `events:PutEvents` on the insights bus only;
  - module 12's Genesys secret, for the participant-data lookup.
- **Logs:** conversation and utterance IDs, channel, sentiment label and score, entity *counts*, outcome and durations. No text and no entity text (E14).
- **README note:** with real data, sending transcripts to Comprehend and Comprehend Medical needs a BAA and your own compliance review. Comprehend Medical is a HIPAA-eligible service, but CareConnect makes no compliance claim.

### 7. Module 01 changes (small)

1. **`enable_transcription`** (default false): sets the flag on the CareConnect queues.
2. **Minimal voice entry**, created only when `frontdoor.voice.number` is set:
   - an inbound call flow `CareConnect Nurse Line voice (<deployment>)`, which plays a greeting from the scenario pack and transfers to the Nurse Line queue;
   - a call route with that number.
3. **Borrowing a number (demo only):** with `frontdoor.voice.borrow_from_route` set (for example `Existing Route`), a `terraform_data` takes the number off that route before the call route is created. Its destroy step puts it back, and it records the route's previous number list in its own state. Both steps use the `GENESYSCLOUD_*` credentials and the standard library. The README labels this demo-only.
4. Module 01's teardown check confirms the borrowed number is back on its route.

## Cost

- **Idle:** about $1/month for the KMS key, plus Secrets Manager reads. There's no always-on compute.
- **Per 5-minute call (about 60 utterances, about 6,000 characters):**
  - Comprehend Medical `DetectEntitiesV2` at $0.01 per 100-character unit, with a 1-unit minimum per request (checked 29 Oct 2026). Short utterances cost 1 unit each, so about 60–80 units: roughly $0.60–0.80. New accounts get 85,000 free units in the first month;
  - Comprehend sentiment on about 30 patient utterances: under $0.01;
  - Lambda, DynamoDB and EventBridge: fractions of a cent.
  - Check current pricing before demos; Comprehend Medical dominates.
- **Genesys side:** voice transcription and recording come under your org's licensing.

## Teardown

`terraform destroy` removes the integration (Genesys deletes the partner source), both buses, rules, the function, the table and the queue. The key is scheduled for deletion. Module 01's destroy returns any borrowed number. Tear down 06 before 01. `teardown_scan` covers the tagged resources and the partner source.

## Testing

- **Unit:**
  - event parsing (final utterances only, status events);
  - the CareConnect filter and its cache;
  - dedupe;
  - the sentiment roll-up under concurrent updates (moto plus a thread test);
  - entity filtering (PHI categories dropped, confidence threshold);
  - event contracts;
  - no text in logs;
  - the org-check script against an HTTP double.
- **Sandbox** (needs you on the phone and on queue):
  - deploy 12, 08, 01 (with the voice entry, transcription on), 06;
  - call the number, answer as the nurse on the Nurse Line, and say a short script that names a medication and a symptom;
  - check analyzed utterances for both channels, a medication entity, a patient sentiment, and `CallEnded` after hang-up;
  - check latency p95, E14, then teardown and E15, with the number back on Existing Route.
- **E12:** utterance in AWS to `UtteranceAnalyzed`, p95 ≤ 1 s.

## BUSINESS_INTENT updates (with this module)

- **Section 8.3:** voice transcription (low latency, "based on queue or flow") and trunk recording, for module 06.
- **Module 01 in the catalog:** voice entry for step 5 (Slice 3).

## Open points for review

1. **Entity confidence threshold:** 0.6 is a starting point, and the sandbox call will show whether it's too noisy.
2. **Language:** English only in v1. Comprehend Medical supports only English. The README says so.
