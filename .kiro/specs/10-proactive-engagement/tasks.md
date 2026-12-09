# Tasks: 10-proactive-engagement (Slice 3)

- [x] 0. Spikes (throwaway, cleaned up): open messaging webhook shape and signature (works); agentless voice campaign and outbound flow (flow syntax and campaign verified; no call placed, because the sandbox org has no outbound PSTN calling)
- [x] 1. Module 08 follow-up grants, built as a separate `ehr-followup` function with its own role (not extra read operations), so the HTTPS API can never reach them. 14 tests on both backends.
- [x] 2. Module 10 scaffold per the module contract (manifest, README, `architecture.mmd`, `infra/`, `tests/`, `flows/`, synced `lib/`)
- [x] 3. Planner: vendored `followup_planned` schema, `careconnect.patient_ref` lookup, grant (reused on duplicates), deterministic schedule names, contact hours, demo delay
- [x] 4. Sender: send claim (at most once), recipient resolution, `{first_name}`-only templates; open messaging, SMS and voice senders; voice contact cleanup with retries
- [x] 5. Inbox: base64 HMAC signature check, org check, 24-hour store, key-protected page
- [x] 6. Infra: KMS, table, DLQ, schedule group, scheduler role, three functions with one role each, rule on module 02's bus, API Gateway (open messaging), Genesys objects per channel, outputs, SSM
- [x] 7. Parameters: `channels.reminder` = `open_messaging | voice | sms`, `reminders.*`, validation rules; scenario `contact_hours`
- [x] 8. Contract copies: `check_contracts` now fails when a schema copied between modules differs (tested by introducing drift)
- [x] 9. Teardown: schedule group and secrets are tagged, so `teardown_scan` covers them; Genesys objects are removed by `terraform destroy`
- [x] 10. Docs: module 10 README, module 08 README (grants), `BUSINESS_INTENT.md` v0.6 (Step 7, catalog row 10, Section 8.3), module index
- [x] 11. `check_all.py` passes (14/14, copy-out for 5 modules)
- [x] 12. Sandbox, open messaging (29 Oct 2026): deployed 12, 08, 01, 02 and 10 with `demo_delay_minutes: 2`; ran a verified web messaging conversation and wrapped it up with `refill_requested`. The reminder was delivered once to the inbox about 2 minutes after scheduling. A duplicate `FollowUpPlanned` gave no second reminder (sender `duplicate`). E14 passed; teardown, then E15 passed. Voice waits for an org with outbound PSTN calling.

## Found in the sandbox (fixed)

- **Scheduler trust policy:** the execution role's `aws:SourceArn` must be the schedule *group* ARN. A schedule ARN pattern made every `CreateSchedule` fail.
- **Duplicates after a schedule has run:** a duplicate `FollowUpPlanned` arriving after the schedule ran re-creates the schedule (the name is free again). The send claim stops the second send, as designed; the docs no longer claim the name alone dedupes.
- **Webhook redelivery:** Genesys Cloud re-sent one webhook 6 s later (the first took longer on a cold start). The inbox now keeps each message ID once.
- **Unverified conversations:** a conversation wrapped up before verification has no `careconnect.patient_ref`, and the planner skips it with `no_patient_ref`, as designed.
- **Demo workitems:** module 02's teardown still needs its demo workitems deleted first (documented in its README).
