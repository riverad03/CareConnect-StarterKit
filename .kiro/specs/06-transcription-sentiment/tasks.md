# Tasks: 06-transcription-sentiment (Slice 3)

- [x] 1. Module 01 (voice settings are three flat variables, `frontdoor_voice_number`, `_route_to`, `_borrow_from_route`, because `to-tfvars` flattens nested parameters): `enable_transcription` on the CareConnect queues; minimal voice entry (greeting from the scenario pack, transfer to the Nurse Line); demo-only number borrowing with restore on destroy; parameters and manifest
- [x] 2. Module 06 scaffold per the module contract (manifest, README, `architecture.mmd`, `infra/`, `tests/`, synced `lib/`)
- [x] 3. Analyzer: event parsing (final utterances, session status), CareConnect filter with cache, dedupe, parallel Comprehend + Comprehend Medical, entity filtering (no PHI categories, confidence ≥ 0.6), sentiment roll-up, events
- [x] 4. Schemas: trimmed transcription event, `utterance_analyzed`, `call_ended`, with examples
- [x] 5. Org-setting check script (read-only), run at plan time
- [x] 6. Infra: integration (transcription topic only), partner bus, rule, analyzer function and role, transcript table (24 h TTL, CMK), insights bus (CMK), DLQ, outputs, SSM
- [x] 7. Unit tests (including no text in logs, concurrent sentiment updates)
- [x] 8. Docs: module 06 README, module 01 README (voice entry, transcription), `BUSINESS_INTENT.md` Section 8.3 and catalog row 01
- [x] 9. `check_all.py` passes
- [x] 10. Sandbox: org transcription setting on; deploy 12, 08, 01 (voice entry, transcription), 06; scripted call to the Nurse Line; both channels analyzed, medication entity, patient sentiment, `CallEnded`; p95; E14; teardown, E15, borrowed number back on its route
  - Result 2026-10-30: passed on the fourth call. 4 utterances analyzed (patient and nurse), MEDICATION 1 and MEDICAL_CONDITION 1, patient sentiment set, `CallEnded` published, analyzer p50 339 ms and p95 442 ms. E14 pass. Teardown 06 → 01 → 08 → 12, E15 pass, the borrowed number returned to "Existing Route".
  - Fixes found by the sandbox:
    - Transcription starts on the IVR leg, before the flow sets the marker, so a "not CareConnect" answer is now rechecked after 5 s instead of cached for 24 h (unit test added).
    - The sandbox test reads every page of the log results.
    - The script names a short drug ("lisinopril"). Comprehend Medical tags "water pill" as a treatment, and transcription misheard "hydrochlorothiazide".
  - Known limitation (documented in the design and README): the last utterances can land after `CallEnded`, so its totals are a snapshot. On the passing call, `CallEnded` had no call sentiment because the only scored patient utterance landed in the same second.
