# Tasks: 08-ehr-data (Slice 2, HealthLake and external FHIR)

- [x] 1. `src/ehr/fhir_client.py`: `FhirClient`, `HealthLakeTransport` (SigV4), `HttpTransport` (optional bearer), with tests
- [x] 2. `src/ehr/backends/fhir.py`: `FhirBackend` (control state delegated to DynamoDB, records in FHIR, outbox, cross-patient check); `DynamoDbBackend.apply_change(record_target=...)` and `write_records` on both backends
- [x] 3. Loader: backend-agnostic `load`, ID prefix and deployment tag, `--backend`, `--delete-external`; `scripts/load_ehr.py`
- [x] 4. Handler: backend selection from `EHR_BACKEND`
- [x] 5. Tests: in-memory FHIR double; every operation test parametrized over both backends; `test_fhir_backend.py`; loader additions
- [x] 6. Infra: `hashicorp/awscc` pinned; `healthlake.tf`; KMS, IAM, Lambda environment, variables, outputs, preconditions
- [x] 7. Parameters and capabilities: all three backends built, `external_fhir` connector built, validation rule; manifest parameters
- [x] 8. `connectors/external-fhir/README.md`; module 08 README (backends, cost, timings, teardown)
- [x] 9. `check_all.py` passes
- [x] 10. Sandbox: external FHIR (HAPI) then HealthLake; per backend: load, step 1 sandbox tests through Genesys, refill prepare + confirm + retry, p95, `log_scan`, teardown (E15) and `--delete-external`

## Changes made during build

- **Retry path moved into operations.** The outbox retry runs through `backend.resume_change()`, called by `confirm_change` when the confirmation is gone. Before, the retry was hidden inside `apply_change`, which `confirm_change` never reached on a retry because `get_confirmation` returned nothing first. DynamoDB's `resume_change` always returns None.
- **Write order.** HAPI rejects references to resources that don't exist yet (HAPI-1094, `MedicationRequest.encounter`). Records are written in `WRITE_ORDER` (Patient, Coverage, Encounter, Condition, …, MedicationRequest, Appointment) and deleted in reverse. The test double enforces references the same way.
- **ID quoting.** Resource IDs are URL-encoded with `safe=""`, so an ID containing `/` can't add path segments.
- **Profiles removed from the scenario pack.** HealthLake validates declared `meta.profile` and rejected MedicationRequest (US Core needs `requester`, which the trim removes). `build_synthetic_data.py` no longer copies Synthea's profile claims, and the pack was regenerated: 651 lines removed, no other changes.
- **Stale lookups.** After a switch of record store or ID prefix, lookups from the earlier load pointed at patients that no longer exist there (`cc-demo-…`), so verify returned `multiple_matches`. The loader records its target (`LOADER#STATE`) and removes the lookups of patients it didn't load whenever the target changes.
- **Names.** `FHIR_CREDENTIALS_ARN` instead of `FHIR_TOKEN_SECRET_ARN`, because detect-secrets flags the keywords `secret` and `token`.
- **Lambda timeout** is 10 s on FHIR backends (5 s on DynamoDB).

## Sandbox results (us-west-2, 27–28 October 2026)

| | external_fhir (HAPI) | healthlake |
|---|---|---|
| Load: 20 patients, 237 resources | 1 min 51 s | 1 min 39 s |
| Step 1 through Genesys (5 tests) | pass, p95 411 ms | pass, p95 454 ms |
| Refill prepare / confirm / repeat confirm | ready / applied / rejected | ready / applied / rejected |
| Guard (second prepare) | already_requested | already_requested |
| `list_active_medications` ×20 (Lambda) | p50 664 ms, p95 691 ms | p50 327 ms, p95 509 ms |
| E14 `log_scan` | pass | pass |
| Cleanup | `--delete-external`: 238 deleted, 0 left (tag search) | data store DELETED on destroy |

- HealthLake data store: created in 15 min 59 s (3.0 min in the spike, which used no customer-managed key) and deleted in 2 min 50 s.
- Teardown 08 → 12: E15 pass, nothing left for `demo`. `params/demo.yaml` is back to `dynamodb`.
- Not exercised in the sandbox: the outbox retry after a failed FHIR write. It's covered by unit tests (`test_failed_fhir_write_is_finished_on_retry`, `test_outbox_is_scoped_to_the_patient_ref`).
