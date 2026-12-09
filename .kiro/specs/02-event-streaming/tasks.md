# Tasks: 02-event-streaming (Slice 1)

Status 28 Oct 2026: done. Built, verified in the sandbox with a real wrap-up, committed (`227f008`) and torn down.

- [x] 1. Scenario pack: wrap-up code display names in `steps/7-follow-up.yaml`
- [x] 2. Module 01: wrap-up codes (resources, queue assignment, mandatory ACW), `wrapup_code_ids` SSM output and Terraform output, manifest, README
- [x] 3. Shared helper `genesys.py` with 9 tests; vendored into module 02
- [x] 4. Schemas and examples: `acw_event`, `workitem_create`, `followup_planned` (E6). Build finding: Genesys sends `eventTime` as epoch milliseconds, so the trimmed event carries `event_time_ms`, and only the five fields the function uses (EventBridge omits variables whose path is missing).
- [x] 5. Function: `planner.py`, `store.py`, `validation.py` (copy of module 08's portable validator; candidate for `shared/` in Slice 2), `handler.py`
- [x] 6. Infrastructure: integration, workbin, worktype; partner bus with source wait; rule + input transformer (`acw-rule.json`) + target with DLQ; CareConnect bus; Lambda + async retries + DLQ; DynamoDB; SQS; KMS; IAM; data protection; SSM; outputs
- [x] 7. Unit tests (28): `test_planner.py`, `test_handler.py` (duplicate, partial failure, crash between create and record, publish failure, logs), `test_rule.py` (filter and trim against a Genesys-shaped sample)
- [x] 8. `teardown_scan.py`: partner event source check, with a test; `events:ListEventSources` added to the scan policy
- [x] 9. README, `module.yaml`, `architecture.mmd`; `check_all.py` passes all 13 checks
- [x] 10. Sandbox:
  - Deploy: 26 resources; partner event source appeared in 2 s and is `ACTIVE`.
  - `TestEventPattern` agrees with the local matcher (CareConnect code matches, other code doesn't).
  - Workitems query by `externalTag` works (design risk 1 resolved).
  - A maintainer answered a web chat and wrapped up with "Refill requested (demo)". The function created the workitem and published `FollowUpPlanned` about 1 s later. Nothing in the DLQ, no errors.
  - `test_step7.py` passes: workitem name, type, workbin, conversation link and due time (wrap-up + 24 h); publish marker set; a replayed event returns `duplicate` and the tag query finds exactly one workitem; the test deleted the workitem.
  - `log_scan` (E14) clean over 6 hours; `governance_scan` passes on 50 resources.
  - Also added: module 01 browser test (`test_browser.py`, Playwright 1.64.1 with installed Chrome) passes through the real Messenger widget.
- [x] 11. Teardown, in order 02 → 01 → 08 → 12, each followed by `teardown_scan` (E15 pass for each and for the whole deployment, including the partner event source). Finding: the first 02 destroy stopped with a 409 because a workitem from an extra demo wrap-up was still in the worktype; after deleting it, destroy finished. The README's teardown section already says to delete demo workitems first. A Genesys org check found no CareConnect queues, wrap-up codes, integrations, flows, web deployments, data actions or workbins left.
