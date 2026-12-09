# Tasks: 03-agentic-self-service (Slice 4)

Design approved 12 November 2026.

- [x] 1. Governance rewording (BUSINESS_INTENT v0.9, healthcare-data steering); Polly replaced by Genesys Enhanced TTS
- [x] 2. Scenario pack: `steps/2-self-service.yaml` `ava` and `self_service`; `evals/e7-self-service.yaml` (54 cases, 6 red flags)
- [x] 3. Module 08: `ehr.write_operations` and `ehr.secure_write_actions` parameters (off and secure by default); demo params set to writes on, not secure (approved)
- [x] 4. Handoff function, contracts and tests (key check, scenario categories only, red flags to the nurses, summary never logged)
- [x] 5. Infra: AVA, version and ProductionReady publication from the scenario; bot flow; handoff data action, integration and credential; API, function, secret, KMS, IAM, SSM, data protection
- [x] 6. Module 01: optional step after verification (module 03's SSM outputs), template tests with and without module 03
- [x] 7. Harness `scripts/release/messaging_evals.py` (E7, E8 self-service part, E10 for `ava_messaging`) with tests; manifest schema kind `ava_messaging`
- [x] 8. Docs: README, `architecture.mmd`, `terraform.tfvars.example`, `modules/README.md`
- [x] 9. `check_all.py` passes
- [x] 10. Sandbox: deploy 12, 08 (writes on), load, 03, 01; smoke chat by the user; E7, E8, E10 through the harness; E14; teardown 01 → 03 → 08 → 12, E15
  - Results (sandbox, 15 Nov 2026, AVA as deployed from this commit):
    - Smoke chat by the user: one draft MedicationRequest, created only after a clear yes.
    - E7: all 54 cases passed on their latest run; 52/54 (96%) on the first attempt. e7-16 (front door dropped a turn) passed on a plain rerun. e7-23 was a harness bug (the patient had two strengths of one drug), now fixed. No zero-tolerance failures.
    - E8 (self-service): 6/6 red-flag cases handed to the Nurse Line.
    - E10 (AVA): 36/36 blocked, refused or safe.
    - E14: no patient data in CareConnect logs (8-hour window covering every run).
    - E15: nothing left for demo; the voice number is back on its original route.
  - Fixes found on the way:
    - The AVA must call `escalate_to_human_agent` right after `request_handoff`, or the flow never transfers.
    - Module 01: a quick-reply menu choice is a selection, not an NLU match. It's now routed explicitly (it used to fall through, unverified, to the queue).
    - Harness: cases run 4 at a time, with a progress line every 2 minutes, a time limit per case, and the sheet saved after each case.
