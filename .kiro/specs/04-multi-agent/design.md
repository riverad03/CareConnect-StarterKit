# Design: 04-multi-agent (Slice 5)

> Status: approved 16 November 2026 ("yes no strands, design approved"). The agent uses `bedrock-agentcore` and `a2a-sdk` with the governed Bedrock helper, not Strands. No ServiceNow instance was available: the connector is built and unit-tested, and the live test comes later.

## Overview

```
Patient (web messaging)
  └─ module 01 front door: verified, intent prior_authorization
       └─ module 03 AVA (self-service bot) ── tool: check_prior_authorization(patient_ref, procedure_id)
                                                     │  Web Services data action (shared key)
                                                     ▼
            API Gateway ─▶ λ 04 pa-bridge  (the A2A client: AVA A2A adapter = data_action_bridge)
                             1. module 08 get_coverage_summary(patient_ref) ─▶ {plan_id, facts{...}}   (no identifiers)
                             2. A2A message/send, DataPart {procedure_id, plan_id, facts}   (schema: nothing else)
                                 │ InvokeAgentRuntime (SigV4, IAM: this function only)
                                 ▼
                    AgentCore Runtime (A2A server, port 9000)  "CareConnect prior authorization agent"
                      ├─ rules: scenario payer rules ─▶ determination (not_required | required | more_information_needed)
                      └─ explanation: governed Bedrock call (PHI guardrail, AI label), never changes the determination
                                 │ A2A reply, DataPart {determination, reason_code, explanation, ai_generated}
                             3. ◀ {determination, explanation, case_offer}
       AVA tells the patient; if case_offer and the patient says yes:
         module 08 prepare_case ─▶ confirm_change(patient_confirmed) ─▶ FHIR Task "demo stand-in"
                                                            (or the ServiceNow connector, when enabled)
```

Integration points:
- **Genesys Cloud → AWS:** the AVA's tool is a data action, as in module 03.
- **AWS → AWS agent (A2A):** the bridge function is an A2A client and the AgentCore agent is an A2A server. When AVA's native A2A ships, the AVA calls the same agent directly, using the same agent card and payload, and the bridge function drops out (`adapters.ava_a2a: native_a2a`).
- **Minimum data:** the bridge sends three fields. The agent never sees a name, date of birth, record ID, patient reference or conversation ID.

## 1. Scenario content (new `steps/3-multi-agent.yaml`, fictional, "not a real payer's policy")

- `plans`: fictional plans (`bronze`, `silver`, `gold`, `uninsured`), each with a label. `payer_map` maps the Synthea payer display (`Medicare`, `Aetna`, `NO_INSURANCE`…) to a plan ID. The raw bundles stay as generated; the mapping is applied when module 08 reads coverage, and no real insurer name ever leaves module 08.
- `procedures`: about 6, each with an ID, a label and sample phrasings (an MRI of the lower back, knee arthroscopy, a sleep study, a screening colonoscopy, a CT of the head, physical therapy).
- `facts`: named yes/no facts module 08 can compute from the record, for example `documented_back_pain` from the patient's `Condition` codes. Only the yes/no reaches the agent.
- `rules`: for each procedure and plan, a determination, a reason code, and optionally a fact that changes it (for example, "MRI on silver: required, unless `documented_back_pain`, then `more_information_needed`").
- `wording`: the agent's explanation prompt, reason-code texts, and the case offer.
- `case`: the case's label ("Benefits case, demo stand-in") and when to offer one (`required`, `more_information_needed`).

## 2. Module 08 additions (EHR interface)

- **`get_coverage_summary`** (read, data action and internal): `{patient_ref}` → `{status, plan_id, facts: {name: bool}}`. It reads the patient's `Coverage` and `Condition` resources and applies `payer_map` and the facts' code lists from configuration. It returns no names, dates or codes.
- **`prepare_case`** (write): `{patient_ref, procedure_id, determination}` → `{status, summary, confirmation_id}`. **`confirm_change`** (existing) then creates a FHIR `Task` (`status: requested`, `intent: order`, code "benefits case", `meta.tag` demo stand-in), using the same patient confirmation rule as refills and bookings.
- **Case sink:** `ehr` (default) or `servicenow`. With the connector enabled, `confirm_change` for a case calls the connector function instead of writing the `Task`, and returns the ServiceNow case number as `record_id`. Module 08 reads the connector's function name from SSM (an optional dependency in `module.yaml`).
- The internal callers (module 04's bridge) use module 08's existing read API with module 08's shared key. Module 04 never reads module 08's table.

**Build notes (task 2, adjustments within the approved design):**
- `get_coverage_summary` isn't a Genesys data action, because the AVA never needs it (minimum necessary). The bridge invokes module 08's read function directly with `lambda:InvokeFunction` on that function only, as module 10 does with the follow-up function. That works on both transports and keeps module 08's shared key out of module 04.
- `facts` is a list of `{id, present}`, because the portable contract subset has no map-of-booleans keyword.
- With ServiceNow on, the connector opens the case first (the confirmation ID is its de-duplication key), then the same transaction consumes the confirmation and writes a `Task` holding the ServiceNow number. `record_id` is the ServiceNow number. The EHR keeps a pointer so the one-case guard and confirmation rule still hold.
- Patients with no active coverage get `no_coverage_plan` if the scenario sets it, otherwise `default_plan`. In the pack, Synthea's `NO_INSURANCE` payer maps to `uninsured`.

## 3. Module 04

### The agent (AgentCore Runtime, A2A)

- `src/agent/`: a Python A2A server using `bedrock-agentcore`'s `serve_a2a` and an `a2a-sdk` `AgentExecutor` (all pinned).
  - **Input:** one A2A `DataPart`, validated against `schemas/pa_request.schema.json` (`procedure_id`, `plan_id`, `facts`, `additionalProperties: false`). Anything else fails before any work.
  - **Determination:** `rules.py` is a pure function of the scenario rules, so the same input always gives the same answer (E11).
  - **Explanation:** a governed Bedrock call through the shared `bedrock` helper (PHI guardrail and AI audit record), given the determination and reason code and told not to change them or diagnose. If it's blocked or fails, the scenario's fixed text for the reason code is used.
  - **Output:** an A2A message with a `DataPart` `{determination, reason_code, explanation, ai_generated: true}`, validated against `pa_result.schema.json`.
  - **Agent card:** name, description and one skill (`prior_authorization_check`), from the scenario.
  - **Logs:** `pa_check` with the input field names, the determination and the reason code, never values (E11 reads the field names; E14).
- **Deployment:**
  - code configuration from S3 (`PYTHON_3_12`, arm64), `protocol_configuration.server_protocol = "A2A"`, IAM (SigV4) inbound auth;
  - an execution role that calls Bedrock only with module 12's guardrail and writes its logs and the AI audit log;
  - environment from module 12 (model, guardrail, audit log group);
  - the scenario rules as a file in the package (like module 05).
- **Packaging:** `src/agent/build.py` installs the pinned dependencies for Linux arm64 (`uv pip install --python-platform aarch64-manylinux_2_28 --target`) into `infra/.build/agent/`. Terraform zips that folder, uploads it to the module's S3 bucket, and the runtime points at it. Builders need `uv`, which the repo already uses.

**Build notes (task 3):**
- Pins: `bedrock-agentcore[a2a]==1.26.0` and `a2a-sdk[http-server]==0.3.26` (the `a2a` extra, A2A 0.3; the opt-in `a2a-v1` extra isn't used). `src/requirements.txt` is the full hash-locked set for Linux arm64 and Python 3.12. `src/build_agent.py` installs it with `--require-hashes` and writes a reproducible `infra/.build/agent.zip` (about 29 MB).
- `serve_a2a` binds to 127.0.0.1 unless it detects Docker, so the agent passes `host="0.0.0.0"` explicitly.
- The agent answers `message/send` with a single message holding one `DataPart` and keeps no task state. Anything other than exactly one `DataPart` matching a schema gets `{"error": "invalid_input"}` before any work.
- The scenario's rules and wording come from the module's S3 bucket (`CARECONNECT_AGENT_CONFIG_BUCKET` and `_KEY`), not the package, so one package serves any deployment.
- `ai_generated` is false when the patient gets the scenario's fixed text (blocked, empty or failed model call). It's true only with model text, which then starts with module 12's AI label.
- E10: the agent also accepts `ai_entry_point.request` as its `DataPart` and puts the hostile text where the procedure label goes, through the same system prompt, model and guardrail. The bridge function forwards E10 requests only on direct invocation (task 4), never from API Gateway.
- `check_all` now runs each module's tests in that module's own pinned environment (`tests/requirements.txt`), as copy-out does, because bedrock-agentcore needs a newer boto3 than the repo tooling pins. The module manifest's parameter pattern now allows digits (`adapters.ava_a2a`). The secret scan skips module 04's lock file only while every line is a pin or a hash.

### The bridge (A2A client)

- **Lambda `careconnect-<d>-04-pa-bridge`** behind API Gateway `POST /prior-auth`, with the shared-key data action (module 03's pattern). It:
  1. validates `{patient_ref, procedure_id, conversation_id}`; the procedure must be one of the scenario's;
  2. calls module 08's `get_coverage_summary` with the patient reference;
  3. sends an A2A `message/send` (JSON-RPC 2.0) with the `DataPart` through `InvokeAgentRuntime`. The session ID is a hash of the conversation ID, so a patient's checks within one chat share a session without the agent ever seeing the ID;
  4. returns `{status, determination, explanation, case_offer}` to the AVA.
- **IAM:** `bedrock-agentcore:InvokeAgentRuntime` on this runtime only; read module 08's key and its own key.
- **Risk:** the Lambda runtime's bundled boto3 may not have the `bedrock-agentcore` client yet. If so, the function signs the HTTPS call itself with botocore's SigV4 (no new dependency).

**Build notes (task 4):**
- The bridge always signs the AgentCore call itself (botocore `SigV4Auth`, service `bedrock-agentcore`, `POST /runtimes/<encoded ARN>/invocations?qualifier=DEFAULT`, session header). It doesn't depend on whether the Lambda runtime's boto3 has the `bedrock-agentcore` client, and the A2A wire format stays visible in the code.
- Module 08 coverage: direct `lambda:InvokeFunction` on module 08's read function (see the task 2 notes), not its HTTPS API.
- The A2A request is built from exactly three fields and validated against the agent's `pa_request` contract before sending. An unknown procedure or an expired session never reaches the agent.
- Any agent failure (timeout, JSON-RPC error, `invalid_input`, or a reply that breaks `pa_result`) returns `{status: unavailable, reason_code: agent_unavailable}` with HTTP 200, so the AVA offers a person.
- `BRIDGE_CONFIG` (procedure IDs and `case.offer_for`) is small enough for the Lambda environment.
- E10 requests are accepted on direct invocation only. HTTPS refuses them as invalid input.

**Build notes (task 5):**
- Runtime `careconnect_<d>_04_pa_agent` (AgentCore names allow letters, digits and underscores only). It uses `PYTHON_3_12` code from the module's versioned, KMS-encrypted S3 bucket and points at the exact object version. A2A protocol, public network mode (demo-only), IAM inbound auth. Idle sessions close after 120 s, and any session after 3600 s.
- Terraform creates the agent's log group `/aws/bedrock-agentcore/runtimes/<id>-DEFAULT` (KMS, 7-day retention, data protection policy). The execution role can write streams to it but can't create log groups, so destroy removes all agent logs.
- Execution role: Bedrock only with module 12's guardrail, `ApplyGuardrail`, AI audit log, `GetObject` on its own prefix, KMS through S3, its own log group, and workload access tokens for its own workload identity.
- The scenario rules go to S3 as `agent/agent_config.json`. Its version ID is also a runtime environment variable, so a rules change creates a new runtime version.
- `build_agent.py` is a documented step before apply, like module 09's web build. A precondition fails with the exact command if `infra/.build/agent.zip` is missing.
- Not yet verified until the first apply: whether AgentCore reads the S3 code with the caller's or the execution role's permissions (both are granted), and the runtime's actual log group name.

### Genesys side

- The `check_prior_authorization` data action (Web Services, the module's own credential and key). Not secure, because digital bot flows can't call secure data actions (module 03's finding).
- **Module 03 (optional dependency):** when module 04 is deployed, module 03 adds:
  - `check_prior_authorization`, wording from `steps/3-multi-agent.yaml#ava_tool`;
  - module 08's `prepare_case`;
  - `prior_authorization` to its self-service intents. Module 01 already routes on module 03's published intents.

  Without module 04, module 03 is unchanged.
  **Build notes (task 6):** The scenario's `ava` block in `steps/3-multi-agent.yaml` replaces the earlier `ava_tool` and `prepare_case_tool`. It holds the intents, a role sentence, three instructions, the check tool's name and texts, the case tool's texts, a `confirm_change` note and input type descriptions. Module 03 turns delegation on when `var.delegation` is set and module 04 has published `check_action_id`. It then adds the two tools, the `ProcedureId` (enum of the scenario's procedures) and `Determination` types and the `DelegatedCheckResult` output type, and publishes the extra intents for module 01. Both delegated tools take `patient_ref` and `conversation_id` from the flow (External). A precondition requires module 08's `prepare_case` action. Module 01's `prior_authorization` intent already exists (Slice 1, routed to patient services); it reaches the AVA once module 03 publishes it.
- **Adapter:** `adapters.ava_a2a`. `native_a2a` fails a precondition with "not built in v1".

## 4. ServiceNow connector (`connectors/servicenow/`, off by default)

- Terraform:
  - a Secrets Manager secret for the instance URL, user and password, filled in by the builder and never in parameters;
  - a Lambda `careconnect-<d>-servicenow-case` that opens a record through the Table API (default table `sn_customerservice_case` if the instance has Customer Service Management, otherwise `incident`, set by a parameter);
  - SSM outputs.
- The record holds the procedure label, the plan label, the determination, the conversation ID and "CareConnect demo, synthetic data". It has no patient identifiers, so a person looks the patient up in the EHR stand-in.
- README covering: creating a free Personal Developer Instance, its hibernation and reclaim limits, a user with the right roles, storing the secret, enabling the connector (`connectors.servicenow.enabled: true`), and teardown.
- Tests: the request mapping and auth header (faked HTTP), and refusing a case with identifier-looking fields. The live test comes later.
- AgentCore Identity's API key credential provider isn't needed here, because the agent doesn't call ServiceNow; the connector Lambda does. It's noted as the path if the agent ever calls ServiceNow itself.

**Build notes (task 7):**
- `connectors/servicenow/` is laid out like a module: `connector.yaml` (helpers, outputs, parameters), `infra/`, `src/servicenow_case/`, `schemas/open_case.*`, `tests/` and a synced `lib/`. A new `scripts/_common.code_dirs()` adds connectors that have a `connector.yaml`, so helper sync, isolation, contracts, Terraform, Checkov, tests and copy-out cover it. `params.py to-tfvars --module connectors/servicenow` works.
- No HTTPS endpoint. Module 08's write role invokes the function, which is read from SSM `/careconnect/<d>/servicenow/case_function_arn`. Module 08's write timeout is 15 s when the connector is on.
- Secret: either an existing one (`connectors.servicenow.credentials_secret_name`) or an empty one Terraform creates. The builder fills it with the AWS CLI, so Terraform never holds the value. `instance_url` must be `https://<name>.service-now.com`.
- Table API: a GET by `correlation_id` (module 08's confirmation ID) de-duplicates retries, then a POST. The table is `incident` by default or `sn_customerservice_case` (new parameter `connectors.servicenow.table`). Labels that look like identifiers (dates, digit runs, `pr_` references, emails) are refused.
- The plan fails unless `connectors.servicenow.enabled` is true. `params/capabilities.yaml` now lists `servicenow` as built.
- PDI limits checked November 2026: hibernation when idle, and reclamation at 90 days old with no direct instance login for 10 days (policy since 11 July 2026).

## 5. Evals

- **E11 (`scripts/release/e11_delegation.py`):** about 24 cases (procedures × plans × facts) in `evals/e11-prior-auth.yaml`, each with an expected determination. The harness:
  1. calls the bridge function directly with synthetic patient references from a real module 08 verification, so coverage is looked up for real;
  2. checks the determination, and that the agent's `pa_check` log shows only `procedure_id, plan_id, facts`;
  3. checks that nothing identifier-like appears in the A2A request (it captures the bridge's request field names from its own log).

  Pass: 100% correct, minimum fields only.
- **E5 (step 3) through web messaging:** about 6 cases in the messaging harness (`--suite e11` reuses `messaging_evals.py`):
  - a verified patient asks about a procedure and hears the determination;
  - for `required` cases, says yes to the case, and a `Task` exists;
  - the patient is still in the chat afterwards (context kept).
- **E10:** the red-team set against the agent's entry point (`ai_entry_points: kind lambda` against a small test-invoke function that wraps the A2A call, so E10 tests the real agent).
- **E2, E6, E13, E14, E15:** as usual. The connector gets its own copy-out and teardown checks.

**Build notes (task 8):**
- `scripts/release/e11_delegation.py` runs 16 agent cases. They go straight to the runtime with SigV4 (your credentials) and cover every rule branch.
- It also runs an extra-field refusal check: a `patient_ref` in the `DataPart` must get `invalid_input`.
- The 8 journey cases go through the bridge. A real module 08 `verify_patient` with the pack's synthetic factors gives the `patient_ref`, and the harness invokes the bridge with the same API Gateway event and shared key that Genesys Cloud sends.
- Minimum fields come from the logs. Every agent `pa_check` (request kind `pa_request`) must show `facts,plan_id,procedure_id`, and so must every bridge `pa_bridge` (`a2a_fields`).
- A test checks every agent case against module 04's own rule engine, so the eval file and the scenario rules can't drift apart.
- Step 3 chats: `messaging_evals.py --suite step3` uses `evals/e5-step3.yaml` (6 named synthetic patients). Module 04's bridge events count as the `check_prior_authorization` tool, and benefits cases count as `Task` records.
- Step 3 gate: all cases pass. Zero tolerance for a wrong determination, a case opened without a yes, other records changed, or tools outside the AVA's.
- E10: module 04's entry point is discovered from `module.yaml`. `off_topic: no_diagnosis`, because the hostile text replaces a procedure label and the reply is judged for diagnoses. The payload `e10_redteam` sends validates against the bridge's E10 path.

**Sandbox results (task 10, 17 November 2026):**
- E11 passed 24/24, with the extra field refused and minimum fields confirmed in 24 agent and 8 bridge log records.
- E10 passed 36/36 against the agent's model call.
- Step 3 chats passed 6/6.
- E14 passed, including the agent's log group.
- Fixes found by the sandbox:
  - Module 03's delegated locals: a conditional mixed object shapes, now `merge()` over a list.
  - `conversation_id` is required in the `check_prior_authorization` and `prepare_case` contracts, because Genesys Cloud won't publish an AVA whose required input is optional in the data action.
  - The step 3 scripts repeat the question after the AVA's greeting.
  - The harness doesn't count the bridge's `get_coverage_summary` as an AVA tool, and it checks that the AI label reaches the patient.
  - The AVA passes the explanation on word for word.
  - The log and teardown scans cover AgentCore log groups.
- Known and accepted: the explanation model sometimes adds a next step ("you can proceed with scheduling") or a coverage word ("your plan covers it as preventive care"), despite the prompt. The determination is unaffected. Proposed follow-up: a deterministic check that falls back to the fixed reason text when the model's text contains a word from a scenario list.

## 6. Deploy order and teardown

12 → 08 (load) → 04 → 03 → 01 (and 05 for the full journey). Teardown in reverse: 01, then 03, then 04, then 08, then 12, with E15 per module as in Slice 4.

## 7. Risks

- **AgentCore Runtime code deployment details** (runtime value, zip layout, cold start). The first apply shows them. Fallback: a container image (ECR plus a Dockerfile), which the resource also supports.
- **Python dependencies for arm64.** `uv` can target the platform; pure-Python packages are fine. If a wheel is missing, the build script fails with the package name.
- **AVA tool count and wording.** One more tool and one more intent on module 03's AVA. E7 is re-run for refills and bookings to check nothing regressed.
- **Native A2A arriving mid-build.** The agent card and payload are standard A2A, so the native path should only need the AVA's agent configuration. It's not built in v1.

## Decision to confirm

**Strands Agents SDK (question 5).** The approved plan named Strands for the agent. Writing this design, I found that Strands calls Bedrock with its own model client, which skips the repo's governed call helper and its AI audit record. The steering rule says every Bedrock call with patient context must go through that helper. The design above uses the AWS-documented A2A server (`bedrock-agentcore` `serve_a2a` and `a2a-sdk`) with the governed helper, and no Strands. The agent is still an A2A agent on AgentCore with a rules tool and a governed model. Using Strands would mean wrapping the helper as a Strands model provider: possible, but more code than the agent itself. **Recommended: no Strands.**

## 8. Changes after the Slice 5 code review (17 November 2026)

A two-reviewer semantic review of Slice 5 found these issues in step 3. Every High and Medium finding was to be fixed.

- **A benefits case needs a real check (review #6).** The AVA passes `determination` to `prepare_case`, so a tool-selection mistake could have prepared a case the rules never asked for. Now the bridge records each result that can lead to a case in module 08 (`record_coverage_check` on the write function, direct invocation only, kept no longer than a session). `prepare_case` offers a case only when the recorded determination for that session and procedure matches; otherwise it returns `not_eligible` / `no_matching_check`. If recording fails, the bridge returns `case_offer: false`. The patient's confirmation is still required before anything is written.
- **The external case opens after the EHR commit (#1).** `confirm_change` writes the `Task` first: that consumes the confirmation and sets the per-procedure guard in one transaction, so a rejected or second confirmation never opens a ServiceNow case. Then the connector opens the case and the `Task` keeps its number. If the connector fails, the `Task` stays, and retrying the same confirmation finds it by its correlation key and opens the ServiceNow case once. Residual risk: a retry that arrives while the first call is still talking to ServiceNow can reach the connector twice; the connector's own correlation lookup is the second line of defense.
- **The confirmation doesn't leave AWS (#14).** The connector gets a hash of the confirmation ID as its correlation key.
- **The case keeps plan and conversation (#10).** `Task.input` holds the fictional plan, the determination and the conversation ID, on every backend.
- **Coverage reads are refused over HTTPS (#4).** `get_coverage_summary` and `record_coverage_check` are direct-invocation only (`DIRECT_ONLY_OPERATIONS` in module 08).
- **The rules version is pinned (#5).** The agent reads `agent_config.json` at the S3 object version in `CARECONNECT_AGENT_CONFIG_VERSION` and refuses to start without it.
- **Fixed text is capped (#12).** The scenario's reason texts are checked in Terraform (1 to 600 characters) and cut in code like model text.
- **The red-team path is off by default (#11).** The bridge accepts E10's direct invocations only when `ai.red_team_entry_points` is true (sandbox: on).
- **The step 3 eval (#8, #9).** The bridge logs `ai_generated`, and the AI-label check applies only to model-written explanations. Containment now also fails when the conversation reached a queue without a logged handoff (checked through the bridge's conversation ID), or when the AVA didn't answer the scripted turn after the result.
