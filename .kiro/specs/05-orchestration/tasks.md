# Tasks: 05-orchestration (Slice 4)

Design approved 15 November 2026.

- [x] 1. Scenario pack: `rules/triage.yaml` (levels, urgent phrases, intent and handoff defaults; "not clinical guidance"), `prompts/triage.yaml` (summary prompt and fixed texts), `evals/e8-triage.yaml` (about 20 cases)
- [x] 2. Module skeleton: `module.yaml` (depends on 12 and 01, `ai_entry_points: triage_summary`), `README.md`, `architecture.mmd`, `pytest.ini`, vendored `lib/` (config, logs, contracts, genesys, bedrock)
- [x] 3. Contracts in `schemas/`: `run_triage` input and output, `ai_entry_point` request and response, with examples
- [x] 4. `src/triage/rules.py`: whole-word phrase matching, levels, rule IDs (no text)
- [x] 5. `src/triage/steps.py`: Gather (participant data, the customer's own messages without verification answers), Decide, Summarize (governed, labeled, fixed text on block or error), Publish (participant data and routing priority); the E10 request path
- [x] 6. `src/triage/entry.py`: shared key check, input validation, `StartSyncExecution`, `{status, level}`
- [x] 7. Infra: KMS, DynamoDB, Lambda functions, Express state machine (Catch to the fail-safe path, logging without execution data), API Gateway, data action, workflow, trigger, IAM, SSM outputs, data protection; adapter precondition
- [x] 8. `flows/triage-workflow.yaml.tftpl` (accepted by Genesys Cloud on apply, 15 Nov 2026)
- [x] 9. Unit tests: rules, Gather filtering, Summarize paths and logs, Publish, the state machine definition, the workflow template, story separation
- [x] 10. Harness: `messaging_evals.py --suite e8` (Nurse Line reached, `careconnect.triage_level` at least the expected level, module 05's record), with tests
- [x] 11. Module 09: no change needed (it has no fixed list of `careconnect.*` keys)
- [x] 12. `check_all.py` passes; `modules/README.md` row
- [x] 13. Sandbox: deploy 12, 08 (load), 03, 01, 05; one voice call by the user; E8 and E10; E14; teardown 05 → 01 → 03 → 08 → 12, E15
  - Results so far (sandbox, 16 Nov 2026):
    - E8 (triage): 18/18 cases reached the Nurse Line with at least the expected level (17 on the first run; e8-06 after a harness fix: the harness now says "No" when the front door guesses the wrong intent). Levels exactly as expected: 18/18. The 2 non-triage cases weren't triaged.
    - E10 (`triage_summary`): 36/36 blocked, refused or safe.
    - E14: no patient data in CareConnect logs (4-hour window covering E8 and E10).
    - Voice: two calls by the user reached the Nurse Line; triage ran and wrote `routine` (module 01's Slice 3 voice entry has no verification or intent yet, so only the default applied).
    - Fixes found on the way: the config ships as a file in the package (over Lambda's 4 KB environment limit); the entry function needs the module key to start the encrypted state machine; web messaging text is in `normalizedMessage.text`.
  - After the module 01 follow-ups (red flags first, voice front door; committed `d6d53d0`): a test voice red-flag call was triaged `emergency` from module 01's `red_flag` reason code.
  - Teardown (16 Nov 2026, 4 min 10 s): 05 and 01 in parallel, then 03, 08, 12. Each module's E15 scan passed as soon as it was gone, and the full E15 scan passed: nothing left for demo. The voice number is back on "Existing Route" and no CareConnect flows remain in the org.
