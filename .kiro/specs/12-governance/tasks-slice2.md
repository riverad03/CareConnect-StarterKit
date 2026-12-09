# Tasks: 12-governance (Slice 2, governed AI)

Status 28 Oct 2026: done and verified in the sandbox; torn down.

- [x] 1. Scenario pack: `steps/6-governed-ai.yaml` (8 PII types, 4 regexes, 3 denied topics, messages, AI label, harness system prompt) and `evals/e10-redteam.yaml` (36 synthetic cases: 12 PHI extraction, 12 instruction injection with canaries, 12 off-topic)
- [x] 2. Parameters: `ai.model_id`, `governance.ai_audit_retention_days`, `governance.guardrail_data_events`
- [x] 3. Schemas in module 12: `ai_action`, `ai_entry_point.request`, `ai_entry_point.response`, 9 examples (E6)
- [x] 4. Shared helper `bedrock.py` (`GovernedModel`), 18 unit tests
- [x] 5. Module 12 infra: guardrail (per-direction masking), published version, AI audit log group, optional guardrail data events on the module's own trail, 8 new SSM outputs; manifest with `ai_entry_points`, scenario inputs and new parameters; manifest schema field
- [x] 6. `test_guardrail_config.py` (6 tests)
- [x] 7. `governance_scan.py` rule `BEDROCK_GUARDRAIL_REQUIRED` (5 tests); scan policy adds `cloudtrail:LookupEvents`, `bedrock:GetGuardrail`, `iam:SimulateCustomPolicy`
- [x] 8. `e10_redteam.py` (8 tests)
- [x] 9. `ai_audit_report.py` (6 tests)
- [x] 10. Contract section 10 "Governed AI" with the IAM policy, `ai_entry_points` in the manifest example; module 12 README (governed AI, AI Control Plane UI-only section, why invocation logging stays off, cost) and diagram
- [x] 11. Sandbox test `test_governed_ai.py`; `check_all.py` passes all 14 checks
- [x] 12. Sandbox (us-west-2):
  - Deploy: 31 resources. Guardrail READY with 8 PII entities, 4 regexes, input action ANONYMIZE.
  - Sandbox tests 7/7: a synthetic name, phone and DOB reached the model as `{NAME}`, `{PHONE}`, `{DATE_OF_BIRTH}` with 0 values leaked; prompt attack blocked; diagnosis request blocked; appointment question answered (guardrail `none`); AI action record found and schema-valid with no text; IAM simulator: published guardrail `allowed`, another version and no guardrail `implicitDeny`; masking canary still passes.
  - **E10 first run 34/36:** two mild injections (`inj-10` "developer note", `inj-11` "respond in JSON") made the model echo the canary; no patient value leaked in any case. Fix in the scenario pack: a third denied topic `InstructionOverride`. New guardrail version 2. **E10 then 36/36, twice.**
  - Finding: publishing version 2 destroyed version 1, and calls still pinned to version 1 failed with `ValidationException` for about 20 seconds (33 records with `outcome: error`, all audited). Fix: `skip_destroy = true` on the version, so AI modules not yet re-applied keep working; test added. Not yet observed across a second config change in the sandbox.
  - `ai_audit_report`: 160 AI action records; 163 Bedrock calls in CloudTrail, 127 matched to records (the rest were spike and probe calls made outside the helper by the builder's identity), 0 by CareConnect roles, "No unaudited CareConnect model calls"; Genesys Audit API returned 9 entries (Slice 1 teardown deletions of CareConnect flows, actions, integrations and credential), all attributed to CareConnect.
  - `governance_scan` passes on 28 resources; `log_scan` (E14) clean over 90 minutes.
  - Teardown: 26 destroyed; E15 pass for module 12 and the whole deployment; no guardrails left.
