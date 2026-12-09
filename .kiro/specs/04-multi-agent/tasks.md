# Tasks: 04-multi-agent (Slice 5)

Design approved 16 November 2026 (no Strands).

- [x] 1. Scenario pack: `steps/3-multi-agent.yaml` (fictional plans and payer map, procedures, facts, rules, wording, AVA tool texts, case settings; "not a real payer's policy"), `evals/e11-prior-auth.yaml`
- [x] 2. Module 08: `get_coverage_summary` (plan ID and yes/no facts only), `prepare_case` plus `Task` creation in `confirm_change`, optional ServiceNow case sink; contracts, data actions, tests
- [x] 3. Module 04 agent (`src/agent/`): A2A server (`bedrock-agentcore` `serve_a2a`, `a2a-sdk`), request and result schemas, deterministic rules, governed explanation, agent card, logs with field names only; build script for arm64; tests
- [x] 4. Module 04 bridge (`src/bridge/`): shared-key HTTP entry, module 08 coverage call, A2A `message/send` through `InvokeAgentRuntime`, result mapping; tests
- [x] 5. Module 04 infra: S3 artifact, AgentCore Runtime (A2A, IAM auth), roles, API Gateway, Lambda, data action, KMS, SSM, data protection; adapter precondition; module.yaml, README, architecture.mmd
- [x] 6. Module 03: optional dependency on module 04 (extra tool, `prepare_case`, `prior_authorization` intent); tests
- [x] 7. ServiceNow connector (`connectors/servicenow/`): secret, Lambda (Table API), SSM outputs, README with PDI setup and limits, tests (faked HTTP)
- [x] 8. Evals: `scripts/release/e11_delegation.py` (determinations, minimum fields); messaging harness suite for step 3; E10 entry point
- [x] 9. `check_all.py` passes; `modules/README.md` row; `BUSINESS_INTENT.md` notes (A2A status, no Strands)
- [x] 10. Sandbox: deploy 12, 08 (load), 04, 03, 01; E11, E10, step 3 chats; E14; teardown with per-module E15
