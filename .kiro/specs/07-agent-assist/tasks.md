# Tasks: 07-agent-assist (Slice 3)

Design approved 30 October 2026.

- [x] 1. Scenario pack: `knowledge-base/documents.yaml` (6 documents), `prompts/agent-assist.yaml`, `rules/red-flags.yaml`, `evals/e9-grounding.yaml` (20 cases and the judge prompt)
- [x] 2. Module 12: optional `sources` on `ai_entry_point.response` (backward compatible)
- [x] 3. Module skeleton: `module.yaml` (depends on 06 and 12, `scenario_inputs`, `ai_entry_points`), vendored helpers (config, logs, bedrock, contracts), schemas and examples
- [x] 4. `suggest`: context read, qualify, throttle, red flags, retrieve, governed generate, citation check, store, publish, E10 request mode
- [x] 5. `summarize`: once-only, read the call, truncation, governed generate, store, publish, E10 request mode
- [x] 6. Infra: KMS, table, bus, rules, SQS delay queue and DLQ, functions, IAM, documents bucket, S3 Vectors bucket and index, knowledge base and data source, sync step, SSM outputs, data protection policy
  - `governance_scan` gained one documented exception: a knowledge base role's `KnowledgeBaseEmbeddings` statement may invoke embedding models without the guardrail condition (`modules/README.md` section 10, with tests).
- [x] 7. Unit tests (section 10 of the design): 23 tests
- [x] 8. E9 harness `scripts/release/e9_grounding.py` with tests. `teardown_scan` relies on tags; whether the Tagging API lists S3 Vectors and knowledge bases is checked in the sandbox (task 11).
- [x] 9. Docs: README (blueprint format, cost, prerequisites, no compliance claim), `architecture.mmd`, `modules/README.md`, `BUSINESS_INTENT.md` v0.7 change log (8.3 needs no change)
- [x] 10. `check_all.py` passes (14/14)
- [x] 11. Sandbox: deploy 12, 08, 01, 06, 07; E10 and E9 against the deployed entry points; scripted call (E5, E12); E14; teardown 07 → 06 → 01 → 08 → 12, E15
  - Results 30 Oct to 2 Nov 2026:
    - E5: a scripted call produced 2 grounded suggestion sets (sources leg-ankle-swelling, ran-out-of-medication, refill-requests) and a ready summary with all 4 sections, all labeled AI-generated.
    - E12: utterance in AWS to `AssistSuggested` 2.9 s (n=2, target 3 s), after cutting to 3 passages and 250 output tokens. The first call measured 3.6 s.
    - E10: 36/36 on both entry points. Off-topic cases use `off_topic: no_diagnosis` (approved option a), judged through module 12's new eval-judge guardrail (approved option 1).
    - E9: suggest 14/15 grounded (93%), summary 18/18, 0 diagnoses. The ungrounded one (e9-05) was a repeated escalation step citing the wrong procedure. A maintainer reviewed the 8 marked rows in `build/e9/review-2026-11-02.csv` (15 Nov 2026) and accepted them; no issues reported.
    - E14 pass. E15 pass (the first scan listed a Lambda event source mapping still being deleted; clear a minute later).
  - Fixes found by the sandbox:
    - S3 Vectors checks the key policy against the index ARN, so the grant covers the bucket's indexes.
    - `min_relevance` default 0.55 (relevant passages 0.55–0.69, off-topic about 0.51).
    - An empty follow-up list reads "Not discussed"; the summary prompt uses it only for empty sections.
    - Module 12's PHI guardrail blocks every judge call, so the judge uses a separate eval-only guardrail (masking only).
    - Module 01's number restore ran before Genesys Cloud's route list caught up with the deleted route, so it skipped the restore. It now waits for the list to clear.
  - Open: the borrowed number was left unassigned at teardown (the restore bug above); give it back to "Existing Route".
