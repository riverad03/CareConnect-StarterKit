# Tasks: 09-agent-app (Slice 3)

Design approved 2 November 2026.

- [x] 1. Prerequisites: Genesys OAuth client stored (from the ava-harness MCP entry, verified against the org); Interaction Widget type present, properties read (`url`, `sandbox`, `permissions`, `groups`, `queueIdFilterList`, `communicationTypeFilter`, `enableWorkitemFilter`); Node 22 LTS installed (Homebrew `node@22`)
- [x] 2. Scenario pack: `steps/5-listen-assist.yaml` (app wording, `widget_queue`)
- [x] 3. Module skeleton: `module.yaml` (depends on 12, 01, 06, 07), vendored helpers (config, logs, contracts), `ws_*` schemas and examples, input schema copies
- [x] 4. `socket_api`: `$connect`, `subscribe` (token and participation check with the agent's token, backlog, split under the size limit), `$disconnect`, `$default`
- [x] 5. `push`: per event type, reads only when subscribed, forgets gone connections
- [x] 6. App (`web/`): PKCE popup sign-in, WebSocket with reconnect, keyed feed reducer, panel (sentiment, suggestions with sources, transcript with entity chips, editable summary with Copy), `config.json`
- [x] 7. Infra: KMS, connections table, DLQ, WebSocket API and stage, functions, IAM, rules on both buses, S3 and CloudFront with origin access control and security headers, OAuth client, group, Interaction Widget, SSM outputs, data protection
- [x] 8. Tests: 21 Python unit tests, 19 app tests (Vitest), sandbox test (E5, E12, refused token)
- [x] 9. Repo tooling: `check_all` "App tests" check (skipped without Node 22), copy-out ignores `dist`, region map test covers module 09
- [x] 10. Docs: README, `architecture.mmd`, `modules/README.md`, `BUSINESS_INTENT.md` change log
- [x] 11. `check_all.py` passes (15/15, including the new App tests check)
- [x] 12. Sandbox: deploy 12 (deployed), 08, 01, 06, 07, 09; scripted call with the panel open (E5 screen, E12 push p95 ≤ 500 ms); refused-token test; E14; teardown 09 → 07 → 06 → 01 → 08 → 12, E15
  - Results 12 Nov 2026:
    - Sign-in: PKCE popup sign-in worked in the Interaction Widget, and the WebSocket accepted the agent on the call. A made-up token got `unauthorized`.
    - E5 screen: transcript lines, sentiment, 2 suggestion sets with sources, call end and the draft summary reached the panel. The user edited the summary and used Copy.
    - E12: `AssistSuggested` to the WebSocket push 150–177 ms (target 500 ms). Utterance in AWS to the screen 0.37–0.68 s.
    - E14 pass. Teardown 09 → 07 → 06 → 01 → 08 → 12; the borrowed number returned to "Existing Route" (module 01's restore fix confirmed). E15 pass (an event source mapping still being deleted cleared a minute later).
  - Fix found by the sandbox: finishing wrap-up closes the panel, and the summary arrives about 17 s after hang-up. The panel now shows "drafting" text after hang-up (from the scenario pack), and the README tells the agent to wait for the draft before wrap-up.
