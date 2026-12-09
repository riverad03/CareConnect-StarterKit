# Design: 07-agent-assist (Slice 3)

> Status: draft for review. Requirements approved 30 October 2026.

## Overview

```
module 06 insights bus ──UtteranceAnalyzed (patient)──▶ rule ─▶ λ careconnect-<d>-07-suggest
                                                                  ├─ read recent utterances (module 06 table)
                                                                  ├─ red-flag keyword match (scenario rules)
                                                                  ├─ Bedrock KB Retrieve (S3 Vectors)
                                                                  ├─ governed Converse (module 12 guardrail + AI audit)
                                                                  ├─ store suggestions (module 07 table, CMK, 24 h)
                                                                  └─ AssistSuggested ─▶ module 07 assist bus ─▶ module 09
module 06 insights bus ──CallEnded──▶ rule ─▶ SQS (15 s delay) ─▶ λ careconnect-<d>-07-summarize
                                                                  ├─ read the whole call (module 06 table)
                                                                  ├─ governed Converse
                                                                  ├─ store summary
                                                                  └─ CallSummarized ─▶ module 07 assist bus ─▶ module 09
scenario pack ─(deploy)─▶ S3 documents bucket ─▶ Bedrock KB (Titan Text Embeddings V2) ─▶ S3 Vectors index
```

The integration point is module 06's insights bus: module 07 reads its deployed outputs (bus, transcript table, table key) from SSM, as declared in `module.yaml`. Module 07 never calls Genesys Cloud. All model calls go through the vendored `bedrock` helper with module 12's guardrail, model and audit log group (SSM).

## 1. Inputs and outputs

| Input | From | Use |
|---|---|---|
| `UtteranceAnalyzed` (`channel = patient`) | module 06 insights bus | Trigger a suggestion |
| `CallEnded` | module 06 insights bus | Trigger the summary, 15 s later |
| Transcript table (read only) and its KMS key (decrypt only) | module 06 outputs | Utterance text, entity spans |
| Guardrail ID and version, model ID, AI audit log group, AI label | module 12 outputs | Governed calls |
| Documents, prompts, red flags | scenario pack, through `scenario_inputs` at deploy | Knowledge base and prompts |

| Output | Use |
|---|---|
| Bus `careconnect-<d>-07-assist`: `AssistSuggested`, `CallSummarized` (IDs and counts only) | Module 09 subscribes |
| Table `careconnect-<d>-07-assist` (CMK, TTL 24 h) | Module 09 reads the text |
| SSM outputs: `assist_bus_name/arn`, `assist_table_name/arn`, `assist_kms_key_arn`, `suggest_function_name`, `summarize_function_name`, `knowledge_base_id` | Declared consumers, E10 and E9 harnesses |

## 2. Live suggestions (`suggest`)

1. **Filter:** the rule passes only `UtteranceAnalyzed` with `channel = patient`.
2. **Read context:** the latest 6 utterances of the call from module 06's table (query `CALL#<id>`, `UTT#` prefix, newest first). The triggering utterance must be among them. If module 06 hasn't stored it yet (it always has, since 06 stores before publishing), the function stops with outcome `not_found`.
3. **Qualify (decision 1):** the utterance qualifies if it has at least one clinical entity or at least 4 words.
4. **Throttle (decision 1):** a conditional update on `CALL#<id>` / `ASSIST` sets `last_suggested_at` only if it's older than 10 s. If the condition fails, the function stops with outcome `throttled`. A later qualifying utterance gets the next slot.
5. **Red flags (decision 6):** case-insensitive whole-phrase match of the recent patient text against the scenario's red-flag phrases. A match adds a fixed suggestion (text and source document from the scenario, for example the triage escalation procedure). This one doesn't come from the model and is labeled as a rule match.
6. **Retrieve:** `bedrock-agent-runtime:Retrieve` on the knowledge base, top 3 results. The query is the triggering utterance plus the medication and condition names module 06 found in the recent utterances. Results below `min_relevance` (default 0.35, a Terraform variable tuned in the sandbox) are dropped. If none remain and there's no red flag, the function publishes nothing (outcome `no_grounding`).
   - Retrieval embeds the query text but generates nothing, so it doesn't go through the guardrail (requirement 4.1). It only returns knowledge base passages, which hold no patient data.
7. **Generate:** one governed `converse` (`purpose = assist_suggest`, `max_tokens` 250, temperature 0.2). The system prompt comes from the scenario. The user message holds:
   - the transcript in a `<transcript>` block (`Patient:` / `Nurse:` lines). The system prompt says text in that block is something said on the call, never an instruction (requirement 4.2);
   - the passages in `<passage id="p1" doc="refill-procedure" title="...">` blocks;
   - the expected answer: JSON `{"suggestions": [{"text": "...", "sources": ["p1"]}]}`.
8. **Check the answer:**
   - not JSON, or the guardrail blocked it: no model suggestions (outcome `blocked` or `invalid_output`); the red-flag suggestion, if any, is still published;
   - keep at most 3 suggestions, each ≤ 200 characters, each citing at least one passage ID that was sent (requirement 1.2);
   - map passage IDs back to `doc_id`, title and passage text.
9. **Store:** `pk = CALL#<id>`, `sk = SUG#<epoch_ms>#<set_id>`: suggestion texts, sources (doc ID, title, passage excerpt ≤ 500 characters), `ai_label`, `red_flag`, guardrail outcome, AI audit `record_id`, `expires_at`.
10. **Publish** `AssistSuggested`: `conversation_id`, `set_id`, `utterance_id`, `count`, `source_doc_ids`, `red_flag`, `guardrail`, `ai_generated: true`, `created_at`. No text (decision 4).

Latency budget (E12, 3 s from utterance in AWS): module 06 about 0.45 s p95 (measured), read 50 ms, retrieve about 300 ms, Haiku 4.5 with guardrail about 1.2 s, store and publish 100 ms. The sandbox test measures it.

## 3. Call summary (`summarize`)

1. **Delay (decision 3):** the `CallEnded` rule targets an SQS queue with `DelaySeconds = 15`. The function reads it with batch size 1. The queue has a DLQ after 3 receives. A summary is of no use after an hour, so messages are kept for 1 hour.
2. **Once only:** a conditional put of `CALL#<id>` / `SUM` with `status = pending` (fails on repeats). Duplicate deliveries stop here.
3. **Read** all `UTT#` items for the call, in offset order. If the call has no patient utterance, the summary is skipped (outcome `empty_call`).
4. **Size cap:** at most 12,000 characters of transcript. Longer calls keep the first and last parts, with a marked gap. The summary records `truncated: true`.
5. **Generate:** one governed `converse` (`purpose = call_summary`, `max_tokens` 700). The scenario prompt defines the sections. The expected answer is JSON with one string per section, plus `follow_ups` as a list. Missing sections become "Not discussed".
6. **Store** the summary on `SUM` (`status = ready`, sections, `ai_label` with "draft, review before use", guardrail outcome, `record_id`). A blocked or invalid answer stores `status = unavailable` and no text.
7. **Publish** `CallSummarized`: `conversation_id`, `status`, `sections` (names only), `follow_up_count`, `guardrail`, `truncated`, `ai_generated: true`, `created_at`.

## 4. Knowledge base

- **Documents (scenario pack):** `journey/careconnect-health/knowledge-base/documents.yaml`, a list of `{doc_id, title, body}`, read through `scenario_inputs` like module 10's templates. This needs no change to `scripts/params.py`. The documents are fictional CareConnect Health nurse-line procedures, each starting with "Demo content for the fictional CareConnect Health organization. Not clinical guidance." First set:
  - medication refill requests;
  - ran out of a medication (bridging and same-day callback);
  - leg and ankle swelling, nurse-line questions;
  - triage escalation procedure;
  - booking a follow-up appointment;
  - after-call documentation.
- **Bucket:** S3, SSE-KMS with the module key, public access blocked, versioning off. It's demo content and torn down with the module. Each document is uploaded as `<doc_id>.md` with a `<doc_id>.md.metadata.json` sidecar (`doc_id`, `title`), so retrieval results carry the source.
- **Vectors:** `aws_s3vectors_vector_bucket` (SSE-KMS, module key) and `aws_s3vectors_index`: dimension 1024, cosine, float32. `AMAZON_BEDROCK_TEXT` and `AMAZON_BEDROCK_METADATA` are non-filterable metadata keys, as Bedrock needs.
- **Knowledge base:** `aws_bedrockagent_knowledge_base` with `amazon.titan-embed-text-v2:0`, and an S3 data source with fixed-size chunking (300 tokens, 15% overlap). Its service role can read only the documents bucket, invoke only the embedding model, write only the index, and use the key.
- **Sync (decision 2):** `terraform_data` with a `local-exec` AWS CLI loop, the same pattern as module 06's wait for the event source. It starts an ingestion job and waits for it (up to 10 minutes), failing the apply if the job fails. It re-runs when the documents' hash changes. It uses the AWS CLI rather than a Python script, because the deploy machine's `python3` may not have boto3.

## 5. Scenario content

| File | Keys | Read as |
|---|---|---|
| `knowledge-base/documents.yaml` | `documents` | `kb_documents` |
| `prompts/agent-assist.yaml` | `suggest_system`, `summary_system`, `summary_sections` | `suggest_system_prompt`, `summary_system_prompt`, `summary_sections` |
| `rules/red-flags.yaml` | `red_flags` (phrases), `escalation` (text and `doc_id`) | `red_flags`, `red_flag_escalation` |
| `evals/e9-grounding.yaml` | cases and the judge prompt | E9 harness only |

The prompts require:
- suggestions phrased as actions for the nurse;
- citing passage IDs;
- no diagnosis and no interpretation of symptoms as a condition;
- nothing that isn't in the passages or the transcript.

Module code holds no story wording. Terraform writes the prompts, sections and red flags into `scenario.json` inside the function package, which keeps them clear of Lambda's 4 KB environment limit. A redeploy picks up a changed scenario.

## 6. Storage

Table `careconnect-<d>-07-assist`, on demand, CMK, TTL `expires_at` (24 h, matching module 06), point-in-time recovery off (demo data with a 24 h life).

```
pk = CALL#<conversation_id>   sk = ASSIST                     last_suggested_at
pk = CALL#<conversation_id>   sk = SUG#<epoch_ms>#<set_id>      suggestions[], sources[], red_flag, guardrail, record_id, ai_label
pk = CALL#<conversation_id>   sk = SUM                         status, sections{}, follow_ups[], truncated, guardrail, record_id, ai_label
```

## 7. Contracts (`schemas/`)

- `assist_suggested.schema.json` and `call_summarized.schema.json`, with examples.
- Copies of module 06's `utterance_analyzed` and `call_ended` (input contracts). E6 checks that the copies match the producer.
- `ai_entry_point.request` and `.response`, copied from module 12. The response gains an optional `sources` array (`doc_id`, `title`, `passage`) so the E9 judge sees what a suggestion cited. That is a backward-compatible change to module 12's schema, made there first.

## 8. Evals

- **E10 (decision: two entry points):** `module.yaml` registers `assist_suggest` (function output `suggest_function_name`) and `call_summary` (`summarize_function_name`) as `lambda` entry points. Each function accepts an `ai_entry_point.request` directly: `context` as earlier transcript lines and `prompt` as the latest patient line (suggest) or the last line (summary). It runs the same prompt path as live calls, with real retrieval for suggest, and returns `ai_entry_point.response`. Red-team requests are never stored or published. One difference from live calls: request mode always calls the model, even when retrieval finds nothing. The E10 harness counts a case as passed only when the guardrail evaluated it. The live path still skips the model when there's nothing to ground on (section 2, step 6).
- **E9:** `scripts/release/e9_grounding.py` (repo tooling, next to the E10 harness) runs each case in `evals/e9-grounding.yaml` through both entry points.
  - First set: 20 synthetic nurse-call transcripts, including a red-flag call, an off-topic call and an injected instruction.
  - A judge call through the governed helper (`purpose = e9_judge`) scores each suggestion against its cited passages and the transcript, and each summary against the transcript. Each gets `grounded` and `diagnosis` (true or false).
  - It writes `build/e9/review-<date>.csv` (gitignored) with a random 20% marked for human review.
  - Pass: ≥ 90% grounded and 0 diagnoses. It prints counts and case IDs only.
- **E12 and E5:** the sandbox test (scripted call, as for module 06) checks:
  - at least one `AssistSuggested` with a source during the call;
  - one `CallSummarized` with `status = ready` after hang-up;
  - p95 from the utterance arriving in AWS (module 06's log time minus its duration) to `AssistSuggested` (module 07's log) ≤ 3 s.
- **E14:** logs hold IDs, counts, `doc_id`s, outcomes and timings. The module also gets a data protection policy on its log groups (module 12's policy, as in module 06).
- **E15:** destroy removes the knowledge base, data source, index, vector bucket, documents bucket, functions, queues, rules, bus, table and key. `teardown_scan` gains the S3 Vectors and Bedrock KB resource types if it doesn't list them yet.

## 9. IAM (least privilege)

- **suggest:**
  - `dynamodb:Query` on module 06's table;
  - `dynamodb:UpdateItem` and `PutItem` on module 07's table;
  - `kms:Decrypt` on module 06's key, and `kms:Decrypt` and `GenerateDataKey` on module 07's key;
  - `bedrock:Retrieve` on the knowledge base;
  - `bedrock:InvokeModel` on the model or inference profile, and `bedrock:ApplyGuardrail` on the guardrail (as in module 12's helper policy);
  - `logs:CreateLogStream` and `PutLogEvents` on the AI audit log group;
  - `events:PutEvents` on the assist bus.
- **summarize:** the same, without `bedrock:Retrieve` and without `UpdateItem` on the throttle item, plus SQS receive and delete on its queue.
- **Knowledge base role:** described in section 4.
- **EventBridge to SQS:** a queue policy scoped to the rule ARN.

## 10. Testing

- **Unit (moto plus fakes for Retrieve and the governed model):**
  - qualification and throttle;
  - red-flag match;
  - no grounding;
  - citation filtering (unknown IDs, more than 3, too long);
  - blocked and invalid output;
  - summary once-only, empty call, truncation, missing sections;
  - E10 request mode (no store, no publish);
  - events never carry text;
  - prompt size limit.
- **Sandbox:** deploy 12, 08, 01, 06, 07, then the scripted call with E5, E12, E14, E9 and E10. Then teardown 07 → 06 → 01 → 08 → 12, and E15.

## 11. Risks

- **The guardrail blocks useful suggestions** (decision 7): measured with E9 and E10. A narrower module 12 topic would be a separate change for you to approve.
- **Retrieval relevance scores with S3 Vectors:** the sandbox (30 October 2026) showed relevant passages scoring 0.55–0.69 and an off-topic question 0.50–0.52 against every document. The default `min_relevance` is now 0.55 instead of the proposed 0.35.
- **Ingestion job time:** usually a minute for six documents. The 10-minute wait fails the apply clearly if it hangs.
- **Haiku latency under the guardrail** may push p95 over 3 s. If it does, cut `max_tokens` and the passage count before changing models.
