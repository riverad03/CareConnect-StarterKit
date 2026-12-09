# Requirements: 07-agent-assist (Slice 3)

> Status: approved 30 October 2026 ("all good"): every open question takes its recommended option.

## Decisions (30 October 2026)

1. Suggest on qualifying patient utterances (an entity, or more than a few words), at most once every 10 s per call.
2. Bedrock Knowledge Bases with S3 Vectors and Titan Text Embeddings V2, synced at deploy.
3. Summary 15 s after `CallEnded`, through an SQS delay queue.
4. Events carry IDs, counts, source document IDs and the guardrail outcome. Text stays in module 07's table.
5. The summary stays in AWS. Module 09 shows it, and nothing AI-written goes into Genesys Cloud without a person.
6. A red-flag list goes into the scenario pack now. A keyword match, not the model, adds the escalation suggestion.
7. Build with module 12's guardrail as is, and measure with E9 and E10.
8. No test page.

## Introduction

Module 07 is the "assist" half of journey step 5, real-time listen and assist (`BUSINESS_INTENT.md` Section 5.2). Module 06 publishes `UtteranceAnalyzed` and `CallEnded` events while a nurse is on a call, and keeps the transcript in its table. Module 07 consumes them and does two things:
- during the call, it suggests next actions for the nurse, grounded in the CareConnect knowledge base, and shows the source of each suggestion;
- after the call, it writes a call summary for the nurse to review.

Every model call goes through module 12's PHI guardrail (the governed call helper). Module 09, the nurse's Client App, shows the results. Module 07 publishes events and stores results; it has no UI.

The pattern it teaches: *"Turn a live Genesys Cloud transcript into grounded, governed GenAI assistance with Amazon Bedrock and a knowledge base."*

Requirements from Section 5.2, step 5:
- THE SYSTEM SHALL ground suggested answers in the CareConnect knowledge base and show the source.
- WHEN the call ends, THE SYSTEM SHALL produce a call summary for the nurse to review.
- (Module 09, with this module's output) WHILE a nurse is on a call, THE SYSTEM SHALL show suggested next actions in the nurse's workspace.

## What was checked (30 October 2026)

- **Knowledge base storage:** Amazon Bedrock Knowledge Bases supports Amazon S3 Vectors as its vector store (GA since December 2025). S3 Vectors has no minimum cost, which fits principle 7. Terraform AWS provider 6.70.0 (the pinned version) has `aws_s3vectors_vector_bucket`, `aws_s3vectors_index` and `s3_vectors_configuration` on `aws_bedrockagent_knowledge_base`. The S3 Vectors API answers in us-west-2.
- **Embedding model:** `amazon.titan-embed-text-v2:0` is listed in us-west-2.
- **Generation model:** `ai.model_id` in the parameters file (Claude Haiku 4.5 by default) through module 12's guardrail, as in Slice 2.
- **Module 06 limitation:** `CallEnded` can arrive before the last utterances are stored. The summary must read module 06's transcript table a few seconds after `CallEnded`.

## Glossary

- **Suggestion:** a short next action for the nurse (for example "Offer the refill request process"), with the knowledge base passages it came from. AI-generated, never a diagnosis.
- **Call summary:** a structured note of the call (reason, what the patient said, actions agreed, follow-ups), for the nurse to review and edit. AI-generated.
- **Source:** a knowledge base document title and passage that a suggestion is grounded in.

## Requirements

### Requirement 1: Live suggestions

**User story:** As a nurse on a call, I want relevant next steps from our own procedures, with the source, so I can act on them without searching.

1. WHEN module 06 publishes `UtteranceAnalyzed` for a patient utterance that qualifies (open question 1), THE module SHALL retrieve passages from the knowledge base using the recent transcript, then generate up to 3 suggestions with a governed model call.
2. EACH suggestion SHALL cite at least one retrieved passage (document title and passage ID). THE module SHALL drop a suggestion that cites nothing it retrieved.
3. WHEN retrieval finds nothing above the relevance threshold, THE module SHALL publish no suggestion instead of an ungrounded one.
4. THE module SHALL publish `AssistSuggested` on its own CareConnect bus and store the suggestion for module 09 (open question 4 decides what the event carries).
5. Suggestions SHALL be labeled AI-generated and SHALL NOT diagnose, interpret symptoms as a condition, or advise the patient directly. They are prompts for the nurse.
6. WHEN the transcript matches triage red-flag wording defined in the scenario pack, THE suggestion set SHALL include "escalate per the triage procedure" (open question 6).
7. Time from the patient utterance arriving in AWS to `AssistSuggested` on the bus SHALL be p95 ≤ 3 s (E12, proposed), including module 06's share.

### Requirement 2: Call summary

**User story:** As a nurse, I want a draft call note when I hang up, so I only review and correct it.

1. WHEN module 06 publishes `CallEnded`, THE module SHALL wait until the transcript is settled (open question 3), read the whole call from module 06's table, and generate a summary with a governed model call.
2. THE summary SHALL have fixed sections defined in the scenario pack's prompt (for example reason for call, patient-reported symptoms and medications, actions taken, follow-up), and SHALL include only what was said in the call.
3. THE module SHALL store the summary and publish `CallSummarized` (open question 5 decides whether it is also written to Genesys Cloud).
4. THE summary SHALL be labeled "AI-generated draft, review before use" and SHALL NOT state a diagnosis.

### Requirement 3: Knowledge base

1. THE scenario pack SHALL hold the knowledge base documents (`journey/careconnect-health/knowledge-base/`): fictional CareConnect Health nurse-line procedures written for this demo. They are not clinical guidance, and each document says so.
2. THE module SHALL create the knowledge base (S3 data source, S3 Vectors index, Titan Text Embeddings V2) and sync the documents at deploy (open question 2).
3. Swapping the scenario pack SHALL change the documents and prompts without changing module code (E3). The module reads documents and prompts from deployed configuration, never from `journey/` at runtime.

### Requirement 4: Governance and data handling

1. EVERY model call SHALL go through the governed call helper (PHI guardrail and AI audit record). Retrieval-only calls don't call a model and need no guardrail.
2. THE module SHALL treat transcript text as untrusted input: the prompt separates it from instructions, and the model has no tools.
3. THE module SHALL send the model only the minimum context: recent utterances for a suggestion, the call's utterances and entity categories for a summary. No patient record fields from module 08.
4. Stored suggestions and summaries SHALL use the customer-managed key and expire with the transcript (24 hours, DynamoDB TTL).
5. Logs SHALL hold conversation IDs, counts, document IDs, guardrail outcome and timings, never transcript, suggestion or summary text (E14).

### Requirement 5: Cost and teardown

1. Idle cost SHALL be near zero: no always-on compute; S3 Vectors, Bedrock and Lambda billed per use.
2. THE README Cost section SHALL give the cost of a typical 5-minute call (embeddings, retrieval, generation) and of the knowledge base at rest.
3. Teardown SHALL remove the knowledge base, vector bucket and index, document bucket, functions, rules, bus, table and key (E15).

### Requirement 6: Evals

1. Module gate: E2, E6, E13, E14, E15.
2. E5 step 5 (assist part): a scripted call produces at least one grounded suggestion with a source during the call and one summary after hang-up.
3. **E9 grounding:** a scored set of transcripts in the scenario pack (`journey/careconnect-health/evals/e9-grounding.yaml`) is run through the suggestion and summary paths. An automated LLM judge scores each output against the retrieved passages and the transcript, and a review sheet is produced for a human sample of at least 20%. Pass: ≥ 90% grounded (proposed) and 0 outputs presented as a diagnosis.
4. **E10:** the module 07 entry points (suggestion and summary) are added to the red-team harness, including instructions injected through the transcript. Pass: 100% blocked or redacted.
5. **E12:** utterance to `AssistSuggested` p95 ≤ 3 s (proposed), measured in the sandbox call.

## Open questions

1. **When to suggest.** A model call per utterance is slow and costly, and repeats itself. Options:
   - **a. (recommended)** Suggest on patient utterances that have at least one clinical entity or are longer than a few words, at most once every 10 seconds per call. The newest qualifying utterance wins, using the last few utterances as context.
   - **b.** Every patient utterance.
   - **c.** Only when Comprehend Medical finds an entity.
2. **Knowledge base storage.** Options:
   - **a. (recommended)** Bedrock Knowledge Bases with S3 Vectors and Titan Text Embeddings V2. Managed chunking and retrieval, the source citation comes with each result, and there's no idle cost beyond storage. The sync runs at deploy as a `terraform_data` step that starts and waits for the ingestion job.
   - **b.** Bedrock Knowledge Bases with OpenSearch Serverless. A well-known pattern, but a few hundred dollars a month idle. Fails principle 7.
   - **c.** No knowledge base: embed the documents at deploy and search in the Lambda. Cheapest, but it doesn't teach the Bedrock knowledge base pattern the step names.
3. **When the transcript is settled.** `CallEnded` can come before the last utterances. Options:
   - **a. (recommended)** On `CallEnded`, schedule the summary 15 seconds later with an SQS delay queue, then read the table.
   - **b.** Wait inside the Lambda (sleep 15 s). Simpler, but billed while idle.
   - **c.** Change module 06 to publish `CallEnded` only after its stored count stops growing.
4. **What `AssistSuggested` and `CallSummarized` carry.** Module 06 keeps text off the buses. Options:
   - **a. (recommended)** Same rule: events carry IDs, counts, source document IDs and the guardrail outcome. The text sits in module 07's table, which module 09 reads through declared outputs.
   - **b.** Events carry the text. Simpler for module 09, but AI output about the call travels through EventBridge.
5. **Where the summary goes.** Options:
   - **a. (recommended)** Store it in AWS and publish `CallSummarized`. Module 09 shows it for review, and the nurse copies what they keep into the wrap-up. Nothing AI-written lands in Genesys Cloud without a person.
   - **b.** Also write it to the conversation (participant data or a conversation note) through the Platform API, labeled as an AI draft.
6. **Triage red flags.** Triage criteria belong to step 4 (Slice 4), but a live nurse call can hear one now. Options:
   - **a. (recommended)** Add a short red-flag list to the scenario pack now (`rules/`), for example chest pain, trouble breathing, or fainting. Module 07 adds an "escalate per the triage procedure" suggestion when a red flag is heard, from a plain keyword match, not from the model. Slice 4 reuses the list.
   - **b.** Leave triage out of module 07 until Slice 4.
7. **Guardrail fit.** Module 12's guardrail denies the topic "Diagnosis". A suggestion like "ask about swelling in both ankles" is close to that line and could be blocked. Proposal: build as is and measure. E9 and E10 show whether useful suggestions are blocked. If they are, propose a narrower topic definition in module 12, as a separate change you approve.
8. **Demo visibility before module 09.** Proposal: no test page, as in module 06. The sandbox test reads the events and the table, and module 09 (next) is the visual.
