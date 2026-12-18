# 04 · Multi-agent collaboration (A2A prior authorization)

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered. The plans and prior authorization rules are fictional and are not any payer's policy.

## What this demonstrates

**Let a Genesys Cloud AVA delegate one task to a specialist agent on AWS over the Agent2Agent (A2A) protocol, sending it only the minimum fields.**

A verified patient asks the AVA (module 03) whether a procedure needs prior authorization. The AVA calls one tool. On the AWS side, a bridge function looks up the patient's fictional plan and a few yes/no facts in the EHR (module 08), then asks a prior authorization agent on Amazon Bedrock AgentCore Runtime over A2A. The agent decides with the scenario's rules and has a governed model phrase the answer. The patient hears the result, and for some results is offered a benefits case for a person to follow up.

Patterns worth copying:
- **A real A2A agent, with a bridge until native A2A ships.** The agent is a standard A2A server (agent card, JSON-RPC `message/send`, `DataPart`s) on AgentCore Runtime. Genesys Cloud AVAs can't call A2A agents natively yet, so a data action and a small A2A client stand in (`adapters.ava_a2a: data_action_bridge`). When native A2A ships, the AVA calls the same agent with the same payload and the bridge drops out.
- **Minimum necessary, enforced twice.** The agent's contract allows exactly `procedure_id`, `plan_id` and `facts`. The bridge builds the request from those three fields only, and the agent refuses anything else before any work. Names, birth dates, record IDs, the patient reference and the conversation ID never reach the agent.
- **Rules decide; the model only phrases.** The determination is a pure function of the scenario's rules, so the same request always gets the same answer (eval E11). The explanation is one governed Bedrock call (module 12's PHI guardrail and an AI audit record). If it's blocked or fails, the patient gets the scenario's fixed text.
- **IAM between agents.** AgentCore Runtime uses IAM (SigV4) inbound auth. Only the bridge's role can invoke this runtime, and the bridge signs the call itself, so the wire format is visible in about 30 lines.

**Where Genesys meets AWS:** [`infra/api.tf`](infra/api.tf#L3-L6), where the AVA's tool, a Web Services data action, calls the bridge's API with a shared key. The agents meet one hop later, in [`src/bridge/handler.py`](src/bridge/handler.py) (`invoke_agent`).

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

Step 3, multi-agent collaboration. After the front door (module 01) verifies the patient, the self-service AVA (module 03) offers the `check_prior_authorization` tool when this module is deployed. Coverage and the benefits case come from module 08 (`get_coverage_summary`, `prepare_case`, `confirm_change`). With the optional ServiceNow connector, cases open in ServiceNow instead of only the EHR stand-in.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph G["Genesys Cloud org"]
    AVA["AVA (module 03)<br/>tool: check_prior_authorization"] -->|"1"| DA["Web Services data action<br/>credential: shared API key"]
  end
  subgraph A["Your AWS account"]
    DA -->|"2. HTTPS POST /prior-auth, x-careconnect-key"| API["API Gateway HTTP API<br/>throttled, access logs"]
    API --> B["Lambda pa-bridge<br/>(A2A client)"]
    B -->|"3. get_coverage_summary(patient_ref)"| EHR["Module 08 read function<br/>plan_id + yes/no facts"]
    B -->|"7b. record_coverage_check (when a case can follow)"| EHRW["Module 08 write function<br/>recorded check for prepare_case"]
    B -->|"4. A2A message/send, SigV4<br/>DataPart: procedure_id, plan_id, facts"| RT["AgentCore Runtime (A2A, port 9000)<br/>prior authorization agent"]
    RT -->|"5. rules decide"| R["Scenario rules<br/>(S3, KMS)"]
    RT -->|"6. governed explanation"| BR["Amazon Bedrock<br/>module 12 PHI guardrail"]
    BR --> AUD["AI audit log (module 12)"]
    RT --> CW["CloudWatch Logs<br/>field names and outcomes only"]
    B --> CW
  end
  RT -->|"7. DataPart: determination, explanation"| B
  B -->|"8. status, determination, explanation, case_offer"| DA
  subgraph I["Optional: evidence investigation (off by default; plan only, never applied)"]
    B -.->|"v2: POST /v2/prior-auth"| WF["Step Functions Standard<br/>task IDs and states only"]
    WF -.-> ADV["Lambda advance"]
    ADV -.-> INV["AgentCore Runtime (HTTP)<br/>investigator: bounded tool loop"]
    INV -.-> DOCS["Synthetic documents and index<br/>(S3, DynamoDB, one patient's scope)"]
    ADV -.-> VER["Verifier<br/>governed Bedrock call"]
    ADV -.-> REV["Review item<br/>protected packet (S3)"]
    RAPI["Lambda review API<br/>Genesys token, role, assignment"] -.->|"decision, SendTaskSuccess"| WF
    RAPI -.-> REV
    WF -.-> RES["Lambda resume<br/>recheck, then the unchanged v1 request"]
    RES -.->|"A2A, as step 4"| RT
  end
```

1. The AVA calls its `check_prior_authorization` tool with the verified patient's `patient_ref`, the `procedure_id` it picked from the patient's question, and the conversation ID.
2. Genesys Cloud POSTs the tool input to the module's API Gateway endpoint with the shared key from its credential. **This is where Genesys Cloud and AWS meet.** The bridge compares the key with Secrets Manager (constant time) before anything else.
3. The bridge exchanges the `patient_ref` for module 08's coverage summary: a fictional plan ID and yes/no facts. The payer's name and the condition codes stay in module 08.
4. The bridge sends an A2A `message/send` to the agent with one `DataPart`: `procedure_id`, `plan_id`, `facts`. **This is where the two agents meet.** The request is signed with SigV4 (`bedrock-agentcore:InvokeAgentRuntime` on this runtime only). The A2A session ID is a hash of the conversation ID.
5. The agent validates the `DataPart` against `pa_request` and applies the scenario's rules.
6. The agent asks Bedrock, through the shared governed helper, to phrase the result in one or two sentences, without changing it.
7. The agent replies with one `DataPart`: `determination`, `reason_code`, `explanation` (labeled AI-generated when the model wrote it) and `ai_generated`.
8. The bridge returns `status`, `determination`, `explanation` and `case_offer` to the AVA. If the agent can't be reached, it returns `status: unavailable` so the AVA offers a person. When the result can lead to a benefits case, the bridge first records it in module 08 (`record_coverage_check`). Module 08 opens a case only for a recorded check, so a case never rests on a determination the AVA passes along by itself. If recording fails, `case_offer` is false.

The bridge logs `ai_generated` with each result, so the step 3 eval checks the AI label only when the model wrote the explanation (after a guardrail block or a model failure the patient gets the scenario's fixed text, which isn't AI-generated).

The agent reads its rules from S3 at the exact object version the runtime was deployed with (`CARECONNECT_AGENT_CONFIG_VERSION`), so every process of one runtime version applies the same rules.

Contracts: [`schemas/`](schemas/). `check_prior_authorization.*` is the data action. `pa_request` and `pa_result` are the A2A `DataPart`s. `ai_entry_point.*` is the E10 path.

## Prerequisites

**Genesys Cloud org:** an OAuth client (client credentials) that can manage integrations and data actions (`integrations` permissions, as for module 08). Module 03's AVA uses the action.

**AWS account:** Amazon Bedrock AgentCore Runtime in your Region (us-east-1, us-west-2 and others; see the [AgentCore Regions list](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-regions.html)). Permissions to create IAM roles, Lambda, API Gateway, S3, KMS, Secrets Manager, SSM and AgentCore runtimes. Model access for module 12's model.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2, and [uv](https://docs.astral.sh/uv/) with Python 3.12. uv builds the agent package for Linux arm64 on any machine; you don't need Docker.

**Other modules:** 12-governance (guardrail, model, AI audit log group, AI label) and 08-ehr-data, deployed with the step 3 scenario inputs. The bridge invokes module 08's read function (`get_coverage_summary`) and its write function (`record_coverage_check`). Set `ehr_read_function_name` and `ehr_write_function_name` to use another module 08 deployment.

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown.

**From the CareConnect repo**, with a parameters file:

```bash
(cd modules/04-multi-agent && uv run --python 3.12 python src/build_agent.py)   # writes infra/.build/agent.zip
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 04-multi-agent
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/04-multi-agent/infra init
terraform -chdir=modules/04-multi-agent/infra apply
```

**From a copy of this folder:**

```bash
uv run --python 3.12 python src/build_agent.py
cp infra/terraform.tfvars.example infra/terraform.tfvars   # then edit it
# Set both ehr_read_function_name and ehr_write_function_name when module 08 isn't in SSM.
export GENESYSCLOUD_OAUTHCLIENT_ID=... GENESYSCLOUD_OAUTHCLIENT_SECRET=... GENESYSCLOUD_REGION=...
terraform -chdir=infra init
terraform -chdir=infra apply
```

Apply takes about 2 minutes; the AgentCore runtime takes most of it. Re-run `build_agent.py` after changing `src/agent/` or `src/requirements.txt`. The zip is reproducible, so an unchanged build uploads nothing. Then redeploy module 03 so its AVA gets the new tool.

## Try it

1. **The agent card.** With credentials that can read it (`bedrock-agentcore:GetAgentCard`):
   `aws bedrock-agentcore get-agent-card --region <aws-region> --agent-runtime-arn "$(terraform -chdir=infra output -raw agent_runtime_arn)"`. You should see the scenario's agent name and the `prior_authorization_check` skill.
2. **The bridge, end to end.** Verify a synthetic patient with module 08's `verify_patient` (see module 08's README) to get a `patient_ref`. Then, in Genesys Cloud **Admin > Integrations > Actions**, open "CareConnect prior authorization - check_prior_authorization" and test it with that `patient_ref` and a procedure ID from the scenario (for example `knee_mri`). You should see `status: ok`, a determination, an explanation starting with the AI label, and `case_offer`.
3. **In the journey.** With module 03 redeployed, chat as a verified patient and ask, for example, "Does my knee MRI need approval?". The AVA tells you the result. For `required`, it offers to have a person follow up, and if you say yes it opens a benefits case (a FHIR `Task` in module 08).
4. **What the agent received.** In the agent's log group (`terraform -chdir=infra output -raw agent_log_group`), each `pa_check` record shows `input_fields: facts,plan_id,procedure_id`, the determination and the reason code, and no values.

Automated version: `scripts/release/e11_delegation.py` (eval E11: every rule branch straight to the agent, plus journey cases through the bridge with real verifications) and `scripts/release/e10_redteam.py` (the agent's model call). The step 3 journey eval (`journey/<pack>/evals/e5-step3.yaml`) checks the AI label and the case offer through module 03's AVA:

```bash
uv run --with websockets scripts/release/messaging_evals.py --deployment <deployment> --region <aws-region> --genesys-region <genesys-region> --suite step3
```

**E10 needs the red-team entry point turned on.** Direct invocations of the bridge (the E10 harness's `ai_entry_point.request`) are refused unless the parameter `ai.red_team_entry_points` is `true` (Terraform variable `ai_red_team_entry_points`, default `false`). Turn it on only in a test deployment where you run E10, then redeploy this module.

## Try it on its own

**Try set:** the foundation (12 and 08) plus module 04. No AVA or channel is needed: the driver calls the bridge the way the data action does.

Deploy the try set (it skips modules already deployed, asks before each apply, builds the agent package first, and writes `.build/try-verify.json` from the pack):

```bash
uv run scripts/try.py 04-multi-agent --params params/<deployment>.yaml
```

Send sample input, from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m bridge.try_it --deployment <deployment> --region <aws-region> --verify-file <verify.json> [--procedure-id <id>]
```

`--verify-file` is required: a JSON file with module 08's `verify_patient` input for a synthetic patient you loaded. The bridge needs a real `patient_ref`, so the driver first verifies through module 08's read function, as module 01's flow does. It then sends `schemas/examples/check_prior_authorization.input.ok.json` with that `patient_ref`, a new conversation ID, and `--procedure-id` if given (use one of your scenario's procedure IDs), to the bridge exactly as API Gateway delivers the data action's request, with the shared key read from the bridge's secret. It's the live path (bridge, module 08 coverage, the A2A agent), never the E10 red-team entry point. Expected output: `module 08 verify_patient: matched`, then `bridge: status ok; determination required` (or `not_required`, `more_information_needed`) `; case offered: yes|no`, and the AI-generated explanation's length (not its text). It never prints the verify file, the `patient_ref` or the key. Your AWS identity needs `lambda:InvokeFunction` on both functions, `lambda:GetFunctionConfiguration` on the bridge and `secretsmanager:GetSecretValue` on its key secret.

**Billable while deployed:** the KMS key and the shared-key secret (about $1.40 a month, see Cost). Each driver run is one short AgentCore session and one governed Bedrock call, fractions of a cent.

**Participant data it reads:** none. The AVA's tool passes `patient_ref` and the conversation ID as data action inputs.

## Adapt it to your use case

The procedures, plans, rules, reason texts, the agent's name and prompt, and when to offer a case are all configuration. In the CareConnect repo they live in the scenario pack (`steps/3-multi-agent.yaml`); a copy of this folder takes them in `terraform.tfvars`. To delegate a different task, change the rules' shape in `src/agent/rules.py` and the `pa_request` and `pa_result` contracts. The A2A server, the bridge and the infra stay the same. To give the agent more context, add fields to `pa_request`, and add them only if the agent needs them to decide.

## Teardown

```bash
terraform -chdir=infra destroy
```

This removes the Genesys Cloud integration, credential and data action, and every AWS resource: the AgentCore runtime, its log group, the S3 bucket with every version (`force_destroy`), the bridge, the API, the secret and the SSM parameters. The KMS key is scheduled for deletion after 7 days, AWS's minimum. Before destroying this module, destroy module 03 (detach module 01 first, as module 03's Teardown shows). While this module's outputs are in SSM, re-applying module 03 keeps the tool, so a re-apply alone doesn't detach it. This is the reverse of the deploy order 12 → 08 → 04 → 03. Then destroy 08 and 12, or re-apply module 03 (and then 01) without this module to keep step 2. Confirm nothing is left:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module 04-multi-agent
```

## Cost

Idle cost is about **$1.40 per month**: the KMS key ($1) and the shared-key secret ($0.40). AgentCore Runtime bills only active sessions, per second, by vCPU and memory (about $0.09 to $0.13 per vCPU-hour and $0.009 to $0.017 per GB-hour, depending on the runtime version; see [AgentCore pricing](https://aws.amazon.com/bedrock/agentcore/pricing/)). Sessions close after 2 idle minutes. Lambda, API Gateway HTTP APIs, SSM standard parameters and S3 storage for a 29 MB package cost nothing or fractions of a cent at demo scale.

Per demo, costs are fractions of a cent per check: one short runtime session, one Bedrock call with a few hundred tokens (module 12's model), and a few Lambda invocations.

## Evidence investigation (optional, off by default)

> **Status: written and tested locally, never applied to AWS or Genesys Cloud.** The Terraform for this section validates and passes Checkov, and the code runs against in-memory and mocked services (moto for DynamoDB and S3). The role lookup against Genesys Cloud, the real Step Functions start, AgentCore Runtime hosting, and every model call are untested against the real services. `main.tf` refuses `investigation_enabled = true` until the maintainers have applied it in a sandbox and removed that guard. Synthetic data only. Not a diagnosis tool, not clinical advice, not HIPAA compliant as delivered.

**What it adds.** Some prior authorization rules depend on a fact the record can't answer (for example "has a clinician documented this diagnosis?"). Module 08 reports such a fact as `unknown`, never as "no". With this feature on, an `unknown` fact starts a bounded search of the patient's synthetic documents. The search proposes evidence, a person decides, and only then do the unchanged rules decide. The patient hears fixed wording that promises nothing: no approval, no coverage, no payment, no call-back, no time.

**How it works** (the dashed part of the diagram):
1. The AVA calls a version 2 tool. The bridge reads the plan and one status per fact from module 08 (`get_coverage_facts_v2`). A complete set takes the fast path: no task, no search. An `unknown` fact opens a task and starts a Step Functions execution.
2. The `advance` function runs the investigator, a bounded loop on its own AgentCore Runtime. It has four read tools and a submit tool, all scoped to one patient, one criterion and the allowed source types by the stored task, never by the model. Every tool result goes through `ApplyGuardrail` before the model sees it.
3. Provenance checks each citation (scope, version, subject, date, stored-text hash, offsets) and cuts quotes from the stored text. A separate verifier call checks the evidence against the criterion and returns enums only. A disabled or failed verifier shows as `unavailable`, never as a pass.
4. The execution waits (`waitForTaskToken`) for the assigned reviewer, up to the scenario's time limit. The reviewer calls the review API with a Genesys Cloud access token. The function resolves the token, requires the scenario's reviewer role and the assignment on every call, and fails closed.
5. A decision wakes the execution. `resume` rechecks everything that could have changed (subject, plan, rules version, evidence hashes and freshness, the reviewer's role, the review version), then sends the **unchanged version 1 request** to the specialist, whose rules decide. A reject, a deferral or "more information" never writes a fact value. A changed rules version invalidates the review and nothing is decided.
6. Anything unanswered in time ends as `EXPIRED`, which is not an answer.

**What it never does.** It never decides from a document on its own, never turns "not found" into "no", never offers a benefits case for a pending, rejected or deferred check, and never sends the model, the verifier or the specialist more than they need (the specialist still receives only `procedure_id`, `plan_id` and `facts`). Document text, queries, quotations and rationale stay in protected storage; logs, traces, the dead-letter queue and the execution history hold IDs, states, counts and reason codes only.

**Turning it on** (not possible yet, by design). The parameters file has an `investigation` section, all off. `scripts/params.py` refuses `enabled: true` until `params/capabilities.yaml` says the infrastructure is built and tried, and refuses `live_connectors_enabled` until that is built. When both are lifted: build the investigator package (`uv run --python 3.12 python src/build_agent.py --investigator`), set `investigation.reviewer_user_id` to the Genesys user ID of a person who holds the scenario's reviewer role, and set `genesys.region`. Then apply this module, and then module 03 with `investigation_ava` set, so its AVA switches to the version 2 tools in one change.

**Who can do what** (`infra/investigation_iam.tf`, one role per function):

| Function | Can | Cannot |
|---|---|---|
| Investigator runtime | Read documents and the index; write its own packet and trace | Write documents, the index, tasks or reviews; call the specialist, the EHR or Step Functions |
| `advance` | Move a task through the automatic steps; call the investigator and the verifier model | Record a decision; call the specialist |
| `review` | Record a decision; wake the paused execution; read what the assigned reviewer sees | Call a model; call the specialist |
| `resume` | Apply a decision; read current facts from module 08; ask the specialist | Call a model; write to the EHR |
| `wait`, `expire` | Keep and drop the wait token; end an unanswered review | Read documents; call a model |
| Bridge (extra) | Admit a task, start the execution, read a result | Anything on the review side |

`infra/investigation_ops.tf` has alarms (dead-letter depth, failed, timed-out and aborted executions, function errors, reviews that expired unanswered, guardrail blocks). No notification target is attached; add your own `alarm_actions`.

**Rollback.** Nothing is ever decided on anyone's behalf, so undoing it leaves no wrong answer behind, only unanswered questions. In this order:
1. **Module 03 first.** Unset `investigation_ava` and re-apply module 03. The AVA goes back to the version 1 check.
2. **Drain.** Set `investigation.admit_new_requests: false` and re-apply this module. The version 2 routes answer 404 and stop admitting. Open reviews can still be decided or expire (72 hours by default). List what's open with `GET /reviews`, and check `aws stepfunctions list-executions --status-filter RUNNING` and the dead-letter queue are empty.
3. **Then switch it off.** Set `investigation.enabled: false` and re-apply. This removes the version 2 data actions, routes, functions, state machine, runtime and **the table and bucket, with whatever tasks were still open in them**. Reconcile open reviews with a person before this step.

Turning `enabled` off first would leave the AVA calling actions that no longer exist.

**E10.** Document text reaches a model in two places, so two entry points are registered in `module.yaml`: `evidence_investigator` (as a tool result in the loop) and `evidence_verifier` (as a passage). One function (`investigation_red_team_function_name`) serves both and exists only when the investigation and `ai.red_team_entry_points` are both on. While it is off, `scripts/release/e10_redteam.py` prints `NOT RUN` for both and does not count them as passed.

**Live connectors (MCP, built, not applied).** With `investigation.live_connectors_enabled`, the four read tools go through an AgentCore Gateway (MCP, IAM inbound auth) to this module's connector Lambda (`src/investigation/connector.py`). A gateway doesn't carry the patient scope, so the investigator's code (never the model) sends the task ID in the `x-careconnect-task` header, the only header the target forwards. The connector loads that task, refuses unless it is `INVESTIGATING` under the deployed rules version, rebuilds the scope from it and runs the same tool code as the in-process path. The investigator's role then loses direct access to the documents and the index and may call only this gateway. Tested over an in-process stand-in for the gateway; never run against a real one. `scripts/params.py` still refuses the flag until it has been applied and tried.

**Cost while deployed.** Standard Step Functions, on-demand DynamoDB, Lambda and SQS cost nothing idle. The extra KMS use is in this module's existing key. An AgentCore session bills only while an investigation runs (under a minute). Each investigation is up to four model turns plus one verifier call, with the caps in the parameters file. Per-investigation cost is not measured yet.

**Where the spec is.** `.kiro/specs/04-evidence-investigation/` (requirements, design, tasks).

## Capability status

| Capability | Status | Path in this module |
|---|---|---|
| Amazon Bedrock AgentCore Runtime, A2A protocol | GA | Built: code-configuration runtime, IAM inbound auth |
| Genesys Cloud AVA tools on Web Services data actions | GA | Built |
| Genesys Cloud AVA native A2A | Announced, not shipped (Nov 2026–Jan 2027) | Adapter `adapters.ava_a2a`: `data_action_bridge` (active); `native_a2a` fails a precondition until it ships |
| Evidence investigation (Step Functions, AgentCore Runtime HTTP, Bedrock, DynamoDB, S3) | GA services; the feature is plan only | Written and validated, not applied; off by default (see the section above) |

The agent uses `bedrock-agentcore`'s `serve_a2a` with an `a2a-sdk` (A2A 0.3) executor, not an agent framework. Framework model clients (for example Strands) call Bedrock directly and would skip the governed call helper and its audit record.

**Demo-only shortcuts:**
- The runtime uses public networking (no VPC). In production, use VPC mode with interface endpoints.
- The shared key is generated by Terraform and stored in local state. In production, rotate it and keep state in a secured backend.
- The data action isn't secure, because digital bot flows can't call secure data actions. Its input and output can appear in Genesys flow execution data, which is acceptable only with synthetic data.
- The rules are fictional and live in this module. In production, a payer's prior authorization service decides (for example through the Da Vinci Prior Authorization Support FHIR implementation guide).

## Optional connectors

None in this module. Benefits cases go through module 08, which can open them in ServiceNow with the [ServiceNow connector](../../connectors/servicenow/README.md).

## Related Genesys blueprints

- [Genesys Cloud blueprints](https://developer.genesys.cloud/blueprints/): search for "AI Studio" and "data actions".
- [Deploy A2A servers in AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-a2a.html) (AWS documentation).
- [A2A protocol specification](https://a2a-protocol.org/).
- [Credential types for the web services data actions integration](https://help.genesys.cloud/articles/credential-types-web-services-data-actions-integration/).

## Rotating the API key

```bash
terraform -chdir=infra apply -replace=random_password.api_key
```

This updates the secret and the Genesys Cloud credential together. The bridge picks up the new key within 5 minutes (its cache lifetime).
