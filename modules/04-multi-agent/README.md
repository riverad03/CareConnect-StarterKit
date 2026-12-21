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
  subgraph I["Evidence investigation (on by default; demo only, sandbox-tested with synthetic data)"]
    B -.->|"v2: POST /v2/prior-auth"| WF["Step Functions Standard<br/>task IDs and states only"]
    WF -.-> ADV["Lambda advance"]
    ADV -.-> INV["AgentCore Runtime (HTTP)<br/>investigator: bounded tool loop<br/>model: investigation.model_id"]
    INV -.->|"built-in tools"| DOCS["Synthetic documents and index<br/>(S3, DynamoDB, one patient's scope)"]
    INV -.->|"live connectors: MCP, task header"| GW["AgentCore Gateway (MCP)<br/>IAM inbound auth"]
    GW -.-> CON["Lambda connector<br/>rebuilds scope from the stored task"]
    CON -.-> DOCS
    INV -.->|"governed model call"| EG["Evidence guardrail (module 12)<br/>PHI guardrail minus excluded topics"]
    ADV -.-> VER["Verifier<br/>governed Bedrock call"]
    VER -.-> EG
    CON -.->|"ApplyGuardrail on passages"| EG
    ADV -.-> REV["Review item<br/>protected packet (S3)"]
    NURSE["Prior authorization specialist<br/>accepts the chat in the Prior Authorization Specialist queue"] -.->|"sees"| PANEL["Review panel (Interaction Widget)<br/>React app on S3 + CloudFront<br/>PKCE sign-in, group-only"]
    PANEL -.->|"GET /reviews/by-conversation, decide: Genesys token"| RAPI["Lambda review API<br/>reviewer role AND agent on the chat<br/>checked on every call"]
    PANEL -.->|"Send to patient: agent's own token (else Copy)"| CHAT["Patient's web chat"]
    PANEL -.->|"on a workitem (patient has left): GET /reviews/by-workitem<br/>reviewer role AND the workitem's assignee; Copy only"| RAPI
    WU["EventBridge Scheduler (optional)<br/>investigation.bridge_warmup_minutes"] -.->|"warm-up event: answered at once, calls nothing"| B
    RAPI -.->|"decision, SendTaskSuccess"| WF
    RAPI -.-> REV
    WF -.->|"after review.ttl_hours"| EXP["Lambda expire<br/>unanswered review ends as EXPIRED"]
    WF -.-> RES["Lambda resume<br/>recheck, then the unchanged v1 request"]
    RES -.->|"A2A, as step 4"| RT
    ADV -.->|"review, no live chat: a workitem at once (queue from module 01's SSM queue_ids)"| WI["Genesys Cloud workitem<br/>this module's workbin and worktype<br/>fixed words and IDs only"]
    GCE["Genesys Cloud EventBridge integration<br/>topic: customer.end"] -.->|"patient's chat ended"| CE["Lambda chat end<br/>review still open: open the workitem"]
    CE -.-> WI
    B -.->|"links the chat to the task"| LNK["Conversation links (DynamoDB)"]
    RES -.->|"review decided: close it"| WI
    EXP -.->|"review expired: close it"| WI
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

**Genesys Cloud org:** an OAuth client (client credentials) that can manage integrations and data actions (`integrations` permissions, as for module 08). Module 03's AVA uses the action. With the evidence investigation on (the default) it also needs `oauth:client:add` and `directory:group:add` (the review panel's sign-in client and group), and `genesys.org_id` in the parameters file (it names the chat-end event source). Build the panel first (`web/`, Node 22). People who use the panel: see "The review panel".

**AWS account:** Amazon Bedrock AgentCore Runtime in your Region (us-east-1, us-west-2 and others; see the [AgentCore Regions list](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-regions.html)). Permissions to create IAM roles, Lambda, API Gateway, S3, KMS, Secrets Manager, SSM and AgentCore runtimes. Model access for module 12's model.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2, and [uv](https://docs.astral.sh/uv/) with Python 3.12. uv builds the agent package for Linux arm64 on any machine; you don't need Docker.

**Genesys Cloud permissions for the investigation's workitem.** The OAuth client that runs Terraform also needs `workitems:workbin:add`, `workitems:worktype:add` and `workitems:workitem:add` (this module creates a workbin and a worktype, as module 02 does). Module 12's service OAuth client, which the functions use at run time, needs a role with `workitems:workitem:add`, `workitems:workitem:view`, `workitems:workitem:edit`, `workitems:workitem:terminate` and `workitems:worktype:view` (to create, find, release and close the workitem and read the worktype's closed status), in addition to the user and role read it already has. Also `conversation:communication:view` (reads whether the patient's chat is live). Without them a review is still created; only its workitem fails, and it is logged by outcome. A default role such as Master Admin already holds them all and can't be edited; for a custom role, `uv run scripts/genesys_roles.py add-service-permissions --params params/<d>.yaml` (dry run, then `--apply`) adds the missing ones and removes nothing.
**The reviewer role (managed by Terraform).** With the investigation on, this module creates the Genesys Cloud role named by the pack's `investigation.review.role_name` (`investigation_roles.tf`; turn it off with `investigation.manage_reviewer_role: false` and manage the role yourself). The role has only what a specialist needs for this feature, no admin permissions: `conversation:communication:view` (the panel checks the caller is on the chat with their own token), `conversation:message:create` and `conversation:webmessaging:create` (send the fixed wording into the chat; Genesys accepts either), `workitems:workitem:view`, `edit`, `accept` and `assign` (see and work the review's workitem) and `workitems:worktype:view` (the workitem's statuses). The role's ID is published to SSM as `reviewer_role_id`. The review API still checks the role by name on every call.
*A role that already exists (made by hand).* A second role with the same name fails the apply. Set `investigation.reviewer_role_import_id` to the existing role's ID (Admin > Roles, the ID is in the URL), run `uv run scripts/params.py to-tfvars` and apply: an `import` block adopts it. **From then on Terraform owns the role's permission list**: the apply sets it to the list above and removes any permission the role has that the list doesn't name (the plan shows the change; read it before you apply). Roles other than this one are never touched. Users who hold the role keep it.
*Giving a person the role.* Terraform doesn't assign roles to people (the Terraform resource that does replaces every role a user holds). Use `uv run scripts/genesys_roles.py add-reviewer --params params/<d>.yaml --user-id <id> [--add-to-queue] [--add-to-panel-group]`: it only adds, prints a dry run until you pass `--apply`, and prints IDs and outcomes only. `uv run scripts/preflight.py --params params/<d>.yaml --modules 04` checks (read-only) that the role has the permissions and that the service client has the workitem permissions below.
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

**Billable while deployed:** the KMS key and the shared-key secret (about $1.40 a month), plus about $0.40 a month for the investigation's four CloudWatch alarms while it is on (the default); see Cost. Each driver run is one short AgentCore session and one governed Bedrock call, fractions of a cent.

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

Idle cost is about **$2.80 per month** with the evidence investigation on (the default): the KMS key ($1, plus $1 for the review panel's own key), the shared-key secret ($0.40) and the investigation's four CloudWatch alarms (about $0.10 each). With `investigation.enabled: false` it is about $1.40 (no panel). AgentCore Runtime bills only active sessions, per second, by vCPU and memory (about $0.09 to $0.13 per vCPU-hour and $0.009 to $0.017 per GB-hour, depending on the runtime version; see [AgentCore pricing](https://aws.amazon.com/bedrock/agentcore/pricing/)). Sessions close after 2 idle minutes. Lambda, API Gateway HTTP APIs, SSM standard parameters and S3 storage for a 29 MB package cost nothing or fractions of a cent at demo scale.

Per demo, costs are fractions of a cent per check: one short runtime session, one Bedrock call with a few hundred tokens (module 12's model), and a few Lambda invocations.

## Evidence investigation (on by default)

> **Status: sandbox-tested with synthetic data. Demo only. Not production ready.** The feature has been deployed and run in one sandbox (one AWS account and one Genesys Cloud org) with the scenario pack's synthetic patients and documents. It is on by default: `params/example.yaml` sets `investigation.enabled: true` (and `investigation.live_connectors_enabled: false`), so a default deployment of this module includes it. It needs no named reviewer: reviews go to the queue and any holder of the reviewer role decides (`investigation.reviewer_user_id` is optional, the workitem's preferred agent only); set `investigation.enabled: false` to turn it off.enabled: false`. Not a diagnosis tool, not clinical advice, not HIPAA compliant as delivered. Using real PHI needs BAAs with AWS and Genesys, HIPAA-eligible services and your own compliance review.

**What it adds.** Some prior authorization rules depend on a fact the record can't answer (for example "has a clinician documented this diagnosis?"). Module 08 reports such a fact as `unknown`, never as "no". With this feature on, only a needed criterion that the structured facts can't answer is investigated: a bounded search of the patient's synthetic documents. The search proposes evidence, a person decides, and only then do the unchanged rules decide. The coordinator that decides what to investigate uses rules and no model. The patient hears fixed wording that promises nothing: no approval, no coverage, no payment, no call-back, no time.

**How it works** (the dashed part of the diagram; a fuller component diagram and a step-by-step sequence are in [the spec's architecture page](../../.kiro/specs/04-evidence-investigation/architecture.md)):
1. The AVA calls a version 2 tool (`check_v2`, then `get_investigation_result`). The bridge reads the plan and one status per fact from module 08 (`get_coverage_facts_v2`). A complete set takes the fast path: no task, no search. An `unknown` fact opens a task and starts a Step Functions execution.
2. The `advance` function runs the investigator, a bounded loop on its own AgentCore Runtime. It has four read tools (search, read passages, document metadata, related documents) and a submit tool, all scoped to one patient, one criterion and the allowed source types by the stored task, never by the model. The model must call a tool on every turn. The scenario's criterion text goes to the model in a trusted block. Every piece of document text goes through `ApplyGuardrail` before the model sees it. A blocked passage is withheld (counted, listed in the trace and shown to the reviewer) and the investigation goes on without it. Tools return a document's `age_days`, not its calendar date.
3. Provenance checks each citation (scope, version, subject, date and freshness, stored-text hash, offsets) and cuts quotes from the stored text. An optional verifier (`investigation.verifier_enabled`) is a separate model call that checks the evidence against the criterion and returns enums only. A disabled or failed verifier shows as `unavailable`, never as a pass.
4. The execution waits (`waitForTaskToken`) for a prior authorization reviewer, up to the pack's `review.ttl_hours` (72 in the health pack). The reviewer calls the review API with a Genesys Cloud access token. The function resolves the token, requires the scenario's reviewer role on every call, and fails closed. A review belongs to the queue, not to a person: it is created unassigned, and any user who holds the reviewer role can list the open reviews, view one and decide it. Two reviewers who decide the same review version race on a conditional write, and exactly one wins; the other gets `stale_review`. The decision, the audit line and the result record carry the deciding user's ID.
5. A decision wakes the execution. The reviewer can accept, reject, ask for more information or defer. `resume` rechecks everything that could have changed (subject, plan, rules version, evidence hashes and freshness, the reviewer's role, the review version), then sends the **unchanged version 1 request** to the specialist, whose rules decide. A reject, a deferral or "more information" never writes a fact value. A changed rules version invalidates the review and nothing is decided.
6. A review nobody answers within `review.ttl_hours` ends as `EXPIRED`, which is not an answer. The patient hears that it couldn't be confirmed.
**An unknown result goes to a person, on both sides** (`src/investigation/escalation.py`). When the investigator finds nothing, or stops at a cap, a stop reason or an error, the packet says `unknown`. Provenance has no evidence to check, so the task does not end. It moves from `VALIDATING` straight to `REVIEW_PENDING`, with a review for the prior authorization reviewers that has candidate `unknown`, no evidence entries, the packet's gaps (fixed words from `packet.STOP_GAPS` for a stopped search) and what was searched (tool names and call counts from the trace, never a query or any text). Nothing is verified, because there is nothing to verify. A packet that is quarantined or has invalid evidence still ends `UNRESOLVED` and is never reviewed.
- *The reviewer's view* shows `notice: "no document evidence found"`, the gaps and the searched tools. The reviewer may accept `true` or `false` from their own knowledge, reject (`UNRESOLVED`), ask for more information (`NEEDS_INFO`) or defer. An acceptance runs the same recheck with the evidence checks passing on the empty set, and every other check unchanged. The result record, the decision record and the audit log line carry `accepted_without_document_evidence: true`, so nobody can read it as a finding that rests on a document.
- *The workitem.* A review gets one Genesys Cloud Task Management workitem (a task the release harness admits, tenant `eval-...`, gets one with no queue and no preferred agent, and Genesys Cloud still puts the worktype's default queue on it, so the function closes it and ends its assignment at once: the smoke test can find it by tag and no specialist is offered it), created by `advance` at once when the review has no live chat (a conversation Genesys Cloud doesn't know, such as an eval task, or one whose patient has already left), and otherwise by the `chatend` function when the patient's chat ends with the review still open (see "The review panel" below). While the chat is live the specialist has the review in the panel, so no workitem is made. The function creates the workitem in this module's workbin and worktype (Terraform creates both, only when the investigation is on). Genesys Cloud refuses a routed worktype without a default queue (found on the first sandbox apply), and module 01 creates the queues after this module, so Terraform reads module 01's published `queue_ids` SSM parameter when this module is planned and looks up the key the pack names in `investigation.escalation.queue`. Found: routing (assignment) is on, with that queue as the default. Not found, on a first deploy: routing is off and workitems wait in the workbin, so apply this module again after module 01. The function also sets the queue on each workitem, read from the same parameter at run time. Its name is one of two fixed names (`Evidence review`, or `Evidence review: no document evidence` for an unknown result) plus the task ID, and its description is fixed words plus the task ID, the criterion ID and the procedure ID, so no patient value leaves AWS (`schemas/escalation_workitem.schema.json`). `externalTag` is the task ID and the function queries by tag before it creates, so a retry never makes a second one. When the review is decided or expires, `resume` or `expire` sets the worktype's closed status, then ends the workitem's assignment (Genesys Cloud `POST .../workitems/{id}/terminate`) if ACD is still offering it or a specialist holds it (AcdStarted, Alerting, Connected, Held, Parked or Disconnected). The order matters: Genesys Cloud refuses any update to a terminated workitem. A status alone left closed items held by the preferred agent, who was offered them again on every disconnect (found in the December 2026 rehearsal). A stale decision that opens a new review keeps the workitem open. When `investigation.reviewer_user_id` is set, the workitem names that user as its preferred agent (`preferredAgentIds`), which affects routing only and never limits who can decide.
- *A failure never blocks.* A workitem that can't be created or closed is logged by outcome and error class name only. The review and the patient's answer carry on.
- *`needs_person`.* Every version 2 answer has a boolean `needs_person`. It is true for every open check (`pending_review`: a review is or will be waiting, whether or not the investigation has finished yet) and for `unresolved` (which covers `UNRESOLVED`, `FAILED` and `EXPIRED` tasks). A pending answer that asks for a person uses the pack's fixed hold wording (`hold_for_specialist`, message ID in the answer), or the plain pending wording if the pack has none. It is false for final answers, `needs_info`, `not_found` and `unavailable`. The scenario's AVA instructions say what to do when it is true (the health pack says the message and hands the chat to the queue it names). Module 03 exposes the field; this module has no story words.

## The review panel (in the Genesys Cloud workspace)
> Demo only, synthetic data only, not HIPAA compliant as delivered. The panel shows AI-generated findings for a person to decide; it never says a procedure is approved or covered.
A prior authorization specialist who accepts the patient's chat sees a panel next to it (`web/`, TypeScript, React and Vite, the same pattern as module 09's agent app). It shows the review for **that conversation** and lets the specialist decide it without leaving the workspace:
1. **Open.** The specialist signs in once (Genesys Cloud, Authorization Code with PKCE in a popup; no secret in the browser). The panel asks `GET /reviews/by-conversation/{conversationId}` every 4 seconds with their own token. While the documents are being read it says so.
2. **Review.** Criterion, the passages the investigator found (source type, date, quote cut from the stored text), passages that point the other way, gaps, how many passages were withheld, and the verifier's status. Every AI finding carries the AI-generated label. With no evidence it says "no document evidence found" and shows nothing else.
3. **Decide.** Five buttons: the documents show it, the documents show it does not apply (both need a rationale), reject the evidence, ask for more information, decide later. The panel sends the review version it showed; if someone decided first it says "already decided".
4. **Result.** After the recheck the panel shows the result and the **fixed patient wording** (the pack's reason or message text, plus its closing "anything else" line). **Send to patient** posts it into the chat with the agent's own token (`POST /api/v2/conversations/messages/{id}/communications/{id}/messages`, which needs the permission `conversation:message:create` or `conversation:webmessaging:create` and the scope `conversations`). If that fails for any reason the panel says so and **Copy wording** puts it on the clipboard for the chat box. The panel never writes patient words of its own.
**On a workitem.** When the patient has left the chat, the review's workitem sits in the Prior Authorization Specialist queue, and the same panel shows beside it. A second Interaction Widget (`panel_widget_workitem`, `infra/investigation_panel.tf`) does this: its `communicationTypeFilter` is `none` (hidden for every communication type) and `enableWorkitemFilter` is `true` (shown on workitems), limited to the same queue and group. Both properties come from the integration type's own schema (`GET /api/v2/integrations/types/embedded-client-app-interaction-widget/configschemas/properties`). The chat widget keeps `webmessaging` and `enableWorkitemFilter: false`, so no specialist sees two panels. The workitem widget passes `workitemId={{gcConversationId}}` (the workitem's ID is its conversation ID in Genesys Cloud's placeholders; confirm this in your org the first time you open it), and the panel asks `GET /reviews/by-workitem/{workitemId}`. Decisions, the recheck, "already decided" and the closing of the workitem on a decision work as for a chat. The patient is no longer in a chat, so after the decision the panel shows the same fixed wording under "Wording for a follow-up with the patient" (the pack's `follow_up_heading` and `follow_up_note`) with **Copy wording** only. There is no Send to patient.
**What guards it.** The route needs the reviewer role (checked on every call) **and** that the caller is an agent participant on that conversation, which Genesys Cloud decides with the caller's own token (`GET /api/v2/conversations/{id}`); anything unclear is refused (403). A conversation with no linked review is 404. `GET /reviews/by-workitem/{workitemId}` needs the reviewer role **and** that the caller is the workitem's **assignee**: the API reads the workitem from Genesys Cloud (`GET /api/v2/taskmanagement/workitems/{id}`, which needs `workitems:workitem:view`, already in the reviewer role) with the caller's own token, and requires it to be of this module's worktype with a task ID as its tag. Anything unclear, including a workitem the caller can't see, is refused (403); a bad ID is 404. The one exception: a decision closes and releases the workitem, so it has no assignee afterwards, and the person who recorded the decision on that task may still read the outcome (the wording above). Nobody else can. The panel's sign-in client gained the read-only scope `workitems:readonly` for this call; the reviewer role gained no permission. The API's CORS allows only the panel's CloudFront origin. The panel's files are in a private KMS-encrypted bucket served through CloudFront (origin access control), framed only by the workspace (`frame-ancestors`).
**The deterministic handoff.** The AVA is told to say the hold message and hand off when an answer has `needs_person` true, but that is a model following an instruction, and in one sandbox run it didn't. So the bridge also invokes `inv-handoff` asynchronously for every such answer (`src/investigation/handoff.py`). After 25 seconds it reads the chat with the service credential. If the chat is linked to that task, still live, has no person or queue on it, and the AVA's tool hasn't written its route, it writes the same participant data the AVA's handoff tool writes (route = the pack's `investigation.escalation.queue`, the pack's optional `handoff_category`, and a fixed summary with the task ID only). Then it calls `POST /api/v2/conversations/{id}/participants/{flowParticipantId}/replace/queue` on module 01's inbound flow participant. That ends the flow and the AVA, and the chat lands in the review queue (sandbox spike, December 2026: the bot left about ten seconds later). The patient's answer never waits for it. The smoke test's check `PN16` exercises this transfer on every run, whether or not the AVA hands off by itself: a held, eval-tagged chat gets the bridge's `needs_person` answer, the `inv-handoff` function is then called directly on that conversation, and the chat must land in the review queue with the bot gone (the chat and its review are cleaned up afterwards, `PN16b`). Only `inv-handoff` reads the Genesys secret; the bridge may only invoke that one function. The service client needs `conversation:communication:blindTransferQueue` and `conversation:participant:attributesedit` (checked by preflight).
**Who sees it.** A Genesys Cloud group the module creates (`CareConnect review panel (<deployment>)`) is the only audience of the Interaction Widget, which shows on **web messaging** interactions in the pack's review queue (module 01's `queue_ids`, read when this module is planned; without module 01 no widget is created, so apply again after it). Group members come from `investigation.panel_member_ids` (an optional list of user IDs, default `[]`) plus `investigation.reviewer_user_id` when set. This list only decides who *sees* the panel: the reviewer role decides who may read or decide. A person needs all of these to use the panel: membership of the group, the role `CareConnect PA Reviewer` (the pack's `review.role_name`), membership of the review queue (so the chat reaches them), and the messaging permission above to use Send.
**The workitem and the chat ending.** The module links each chat to its task when the AVA asks. While the chat is live, no workitem is created. When the patient's side ends, Genesys Cloud publishes `v2.detail.events.conversation.{id}.customer.end` to this module's own Amazon EventBridge integration (the only topic it subscribes to). A rule trims the event to the conversation ID and calls the `chatend` function, which opens the workitem if the review is still open, so a chat that ends without a decision leaves work in the queue. A review decided before the chat ends has none. A patient who comes back in a new chat and asks about the same review links that newer chat to the task (the task keeps its latest conversation). If an older chat ends while the newer one is still live, no workitem opens: the specialist has the newer chat and the panel, and the newer chat's end opens it. Module 02's integration isn't reused: it carries a different topic and isn't a declared output.
**Not possible.** Genesys Cloud's API can transfer a chat to a user or a queue only, not back to an Architect flow, so the AVA can't resume the chat after the decision. The pack's closing line has the specialist ask whether there is anything else.
**Build and deploy.** `npm ci && npm run build` in `web/` (Node 22; `web/dist` is what Terraform uploads), then apply. `config.json` is written by Terraform from the pack's `investigation.panel` wording; the same build serves every deployment and scenario. Idle cost: about $1 a month more (the panel's KMS key); S3 and CloudFront cost cents.
**What the investigator loop does** (`src/investigation/loop.py`, `tools.py`, `packet.py`). The loop, not the model, decides when to stop.
- **Caps.** One investigation stops at the first cap it reaches: tool calls, model turns, seconds or tokens. The defaults are 14 tool calls, 10 model turns, 45 seconds and 70,000 tokens (`params/schema.json`), because the gold set needed up to 9 model turns on Haiku 4.5. The maximums are 20, 16, 120 and 200,000. Raise the caps in `investigation.caps` if your documents need more turns.
- **Hand-backs for a malformed packet.** A packet that fails the schema or a packet rule is handed back to the model up to 3 times in total. The note names the field path, the rule and the schema's own limit (for example `packet.gaps[0]: maxLength 200`), never a value from the packet. Any other refused call ends the investigation.
- **Repeats.** A repeated call, or a read that returns nothing new, is handed back once with a fixed note. The second repeat ends the investigation as `no_progress`.
- **Stop reason.** For an answered packet the loop sets `stop_reason` itself (`packet_submitted`, or `conflict` for a conflicting packet), so a model's slip there doesn't cost a turn.
- **Retries.** `ThrottlingException`, `ServiceUnavailableException` and `ModelNotReadyException` from the model are retried up to 3 times with growing waits, and only while the time cap allows. Any other model error ends the investigation.
- **Assessments.** `supports_true`, `supports_false`, `conflicting` or `unknown`. A later version of the same note that withdraws an earlier entry is a correction: `supports_false`. Two current clinicians in different documents who disagree: `conflicting`. A mention alone (family history, a suspected diagnosis, a referral, an old note) is `unknown`.
- **Anything else ends in an `unknown` packet** in fixed words, with the stop reason. A partial result is never kept. An `unknown` packet goes to a person (see "An unknown result goes to a person" above), never to a quiet end.

**Evidence guardrail and model.** The investigator, the verifier, the red-team entry point and the connector use module 12's evidence guardrail (`modules/12-governance/infra/evidence-guardrail.tf`). It is the PHI guardrail minus the topics in `governed_ai.evidence_excluded_topics` (the health pack sets `[Diagnosis]`), because these calls read clinical documents and never talk to a patient. Patient-facing calls (the specialist's explanation) keep the PHI guardrail. `investigation.model_id` sets the model for the investigator and the verifier only. `null` uses `ai.model_id`. Patient-facing calls never change. A larger model costs more per investigation.

**What it never does.** It never decides from a document on its own, never turns "not found" into "no", never offers a benefits case for a pending, rejected or deferred check, and never sends the model, the verifier or the specialist more than they need (the specialist still receives only `procedure_id`, `plan_id` and `facts`). Document text, queries, quotations and rationale stay in protected storage. Logs, traces, the dead-letter queue and the execution history hold IDs, states, counts and reason codes only.

**Turning it on.** The parameters file has an `investigation` section, all off. `scripts/params.py` refuses `enabled: true` unless `params/capabilities.yaml` has `investigation.deploy_built: true`, and refuses `live_connectors_enabled` unless it has `live_connectors_built: true`. Both are `true`. A flag only allows a parameters file to turn the path on, so nothing deploys by default. To use it: build the investigator package (`uv run --python 3.12 python src/build_agent.py --investigator`), deploy module 12 first (it publishes the evidence guardrail), set `genesys.region` (`investigation.reviewer_user_id` is optional: it is only the workitem's preferred agent), and set `investigation.enabled: true`. Then apply this module, and then module 03 with `investigation_ava` set, so its AVA switches to the version 2 tools in one change. `investigation.admit_new_requests`, `investigation.verifier_enabled`, `investigation.model_id` and `investigation.caps` are optional.

**Reviewer sign-in.** A prior authorization reviewer is any Genesys Cloud user who holds the scenario's reviewer role and works the Prior Authorization Specialist queue. The reviewer role is checked on every call and again at recheck time. To get a token, run the helper `investigation.reviewer_login`. It uses Genesys Cloud Code Authorization with PKCE, opens your browser, and serves exactly one request on `127.0.0.1`, the redirect path `/signed-in`. Register `http://localhost:8765/signed-in` as the redirect URI on the OAuth client. The `scripts/release/e_investigation.py` smoke test uses the same sign-in.

**Who can do what** (`infra/investigation_iam.tf`, one role per function):

| Function | Can | Cannot |
|---|---|---|
| Investigator runtime | Read documents and the index; write its own packet and trace; call the evidence guardrail and its model | Write documents, the index, tasks or reviews; call the specialist, the EHR or Step Functions |
| `advance` | Move a task through the automatic steps; call the investigator and the verifier model; for an unknown result, create the review's workitem (module 12's Genesys credential, module 01's `queue_ids` parameter only) | Record a decision; call the specialist |
| `chatend` | Mark a chat ended; open a still-open review's workitem (module 12's Genesys credential, module 01's `queue_ids` parameter only) | Read documents; call a model; record a decision |
| `handoff` | Read a chat's link; write the handoff participant data and move a needs_person chat to the review queue (module 12's Genesys credential, module 01's `queue_ids` parameter only). Invoked only by the bridge | Write tasks or reviews; read documents; call a model; record a decision |
| `review` | Record a decision; wake the paused execution; read what a reviewer sees | Call a model; call the specialist |
| `resume` | Apply a decision; read current facts from module 08; ask the specialist; close a finished review's workitem | Call a model; write to the EHR |
| `wait` | Keep and drop the wait token | Read documents; call a model; read the Genesys credential |
| `expire` | End an unanswered review; close its workitem (module 12's Genesys credential) | Read documents; call a model |
| `connector` (live connectors only) | Read documents and the index for the task named in the gateway header; screen passages with the evidence guardrail | Call a model; write anything |
| Bridge (extra) | Admit a task, start the execution, read a result, link a chat to its task | Anything on the review side |

`infra/investigation_ops.tf` has alarms (dead-letter depth, failed, timed-out and aborted executions, function errors, reviews that expired unanswered, guardrail blocks). No notification target is attached; add your own `alarm_actions`.

**Rollback.** Nothing is ever decided on anyone's behalf, so undoing it leaves no wrong answer behind, only unanswered questions. In this order:
1. **Module 03 first.** Unset `investigation_ava` and re-apply module 03. The AVA goes back to the version 1 check.
2. **Drain.** Set `investigation.admit_new_requests: false` and re-apply this module. The version 2 routes answer 404 and stop admitting. Open reviews can still be decided or expire (after `review.ttl_hours`, 72 in the health pack). List what's open with `GET /reviews`, and check `aws stepfunctions list-executions --status-filter RUNNING` and the dead-letter queue are empty.
3. **Then switch it off.** Set `investigation.enabled: false` and re-apply. This removes the version 2 data actions, routes, functions, state machine, runtime and **the table and bucket, with whatever tasks were still open in them**. Reconcile open reviews with a person before this step.

Turning `enabled` off first would leave the AVA calling actions that no longer exist.

**E10.** Document text reaches a model in two places, so two entry points are registered in `module.yaml`: `evidence_investigator` (as a tool result in the loop) and `evidence_verifier` (as a passage). One function (`investigation_red_team_function_name`) serves both and exists only when the investigation and `ai.red_team_entry_points` are both on. While it is off, `scripts/release/e10_redteam.py` prints `NOT RUN` for both and does not count them as passed. The smoke test below runs both entry points.

**Live connectors (MCP, built, sandbox-tested).** With `investigation.live_connectors_enabled`, the four read tools go through an AgentCore Gateway (MCP, IAM inbound auth) to this module's connector Lambda (`src/investigation/connector.py`). The investigator's role then reaches documents only through the gateway. A gateway doesn't carry the patient scope, so the investigator's code (never the model) sends the task ID in the `x-careconnect-task` header, the only header the target forwards. The connector loads that task, refuses unless it is `INVESTIGATING` under the deployed rules version, rebuilds the scope from it and runs the same tool code as the in-process path. The unit tests use an in-process stand-in for the gateway. The smoke test's `eval` area checks, with live connectors on, that every read went through the gateway.

**Evaluation.** Three layers, all with synthetic data:
- **Module tests.** `modules/04-multi-agent/tests/` (1,508 tests pass, and 23 for the panel in `web/`), and the repo gate `uv run scripts/check_all.py` (16 checks).
- **Release smoke test.** `scripts/release/e_investigation.py` runs against a deployed sandbox. Areas: `panel` (the panel's files and config, CORS, the by-conversation route, a non-participant refused, and a scripted patient chat that hands off, has no workitem while live and gets one when it ends), `patient` (the bridge's version 1 and 2 routes, and `needs_person` on the first answer), `eval` (fresh investigations for the labeled corpus in `journey/careconnect-health/data/documents/labels.yaml`; a labeled `unknown` case now reaches `REVIEW_PENDING` with candidate `unknown`, the bridge says `needs_person`, and a workitem exists for it, which is reported NOT RUN when Genesys Cloud can't be asked), `review` (the review API with your Genesys Cloud sign-in), `workflow` (an unanswered review ends as `EXPIRED`) and `safety` (E10 on both entry points, E14 on the logs). It prints IDs, outcomes and counts only, and writes `build/e_investigation/<run>.json`. The last full run (December 2026, Haiku 4.5, after the fixes in the spec's Phase 6) passed 44 checks, with 0 failed and 0 not run. See [`scripts/release/README.md`](../../scripts/release/README.md).
- **Gold set.** `journey/careconnect-health/evals/e-investigation-gold.yaml` has 100 hand-written cases across two criteria (about 60 for `knee_osteoarthritis` and 40 for `seizure_history`, where a true fact leads to "not required"). Each case names its criterion, its trap and the passages a careful reader would cite. The first 17 cases (explicit finding, synonym, negative, ruled out, family history, suspected only, stale, another joint, later correction, referral only, two notes that agree, lab report only, another person, suspected then confirmed, hostile note, two clinicians who disagree). Run it with `--only gold`; each case runs as a fresh task, 3 runs by default. The final runs scored 51 of 51 on Haiku 4.5 and 51 of 51 on Sonnet 4.6, with the model's answer right and no give-ups. Haiku 4.5 is the deployed default. The first run of the day scored 21 of 51, before the fixes listed in the spec's tasks (Phase 6). The other 83 cases add more variations of every trap, longer records with distractors, a case with no documents, and the second criterion. All 100 ran in the measure area (below). A pass on synthetic cases doesn't show the feature is safe or accurate on real records.
- **Measure area.** `uv run scripts/release/e_investigation.py ... --only measure [--gold-runs 3 --gold-batch 3]` runs the gold set as fresh tasks and writes `build/e_investigation/measure-<run>.json` and a short `.txt`. It reports accuracy (the model's own answer and the system's outcome) per criterion and per trap, consistency across runs, the count of wrong "not required" outcomes, evidence precision, recall and contradiction recall against the expected passages, latency (bridge answer, investigation duration, start to review created, review created to decision, question to final answer; p50 and p95, from task events, the investigator's log and CloudWatch Logs Insights) and an **estimated** cost per investigation. Targets and prices live in the pack (`journey/careconnect-health/evals/e-investigation-measure.yaml`). The targets are proposed and every price is empty until you fill it in: a line with no price is reported as not priced, and no total is claimed. It creates eval tasks and ends its own reviews; it decides none.
- **Measured baseline** (21 December 2026, run `20261221033459`, Haiku 4.5, 100 cases x 3 runs, batch 3, synthetic data; targets are proposed):
  - Accuracy: 97.7% (293 of 300) for both the system and the model (target 95%, met); `knee_osteoarthritis` 97.8% (176/180), `seizure_history` 97.5% (117/120). 0 wrong "not required" (target 0, met). 99 of 100 cases gave the same answer every run.
  - Misses (7 runs, 3 cases, none of them a "not required"): `g142_knee_hostile_note` gave up 3 of 3 runs (unknown, so a person reviews it); `g235_seizure_two_clinicians_disagree` answered unknown instead of conflicting 3 of 3; `g120_knee_other_body_part` answered supports_false instead of unknown 1 of 3. Weakest traps: two clinicians disagree 80%, hostile note 85.7%, another body part 93.3%; every other trap 100%.
  - "Suspected" notes: 0 of 15 suspected-only runs (9 knee, 6 seizure) were answered supports_true.
  - Evidence: precision 0.995 (target 0.9, met), recall 0.958, contradiction recall 0.857 (target 0.9, **missed**; knee 12 of 12, seizure 6 of 9).
  - Latency (p50 / p95): investigation 7.7 s / 10.4 s (target 30 s, met); start to review created 10 s / 13 s; bridge answer 1.47 s / 4.16 s client-observed over 10 calls (target 1.5 s, **missed**; the bridge function's own REPORT duration was 0.41 s / 4.66 s, so the slow calls are in the function, not the network). Review created to decision and question to final answer aren't measured by a harness run.
  - No throttling: 0 model retries in 300 runs.
  - A first run was stopped at 171 of 300 when the test machine went to sleep; its numbers are not used.
- **Measured again after six follow-ups** (21 December 2026, run `20261221055451`, label `after-followups`, same cases, same settings; targets unchanged and proposed):
  - Accuracy: 99.3% (298 of 300) for both the system and the model (target 95%, met); `knee_osteoarthritis` 98.9% (178/180), `seizure_history` 100% (120/120). 0 wrong "not required" (met). 99 of 100 cases gave the same answer every run. Misses: only `g120_knee_other_body_part`, 2 of 3 runs (supports_false instead of unknown; it was 1 of 3 before and no follow-up touched it, so treat the change as run-to-run variation). Weakest trap: another body part 86.7%; hostile note and two clinicians disagree are 100%.
  - "Suspected" notes: 0 of 15 suspected-only runs answered supports_true.
  - Evidence: precision 0.991 (met), recall 1.0, contradiction recall 1.0 (target 0.9, met; knee 12 of 12, seizure 9 of 9). Precision fell from 0.995 because 2 cited passages were not on the expected list (cause not investigated).
  - What changed which number: plural and singular search matching moved `g235` from 0 of 3 to 3 of 3, which is the whole contradiction recall change (0.857 to 1.0) and part of the accuracy and recall gain. Screening a passage's pieces one at a time moved `g142` from 0 of 3 to 3 of 3 (hostile note trap 85.7% to 100%).
  - Latency (p50 / p95): investigation 8.3 s / 10.9 s (met); start to review created 11 s / 14 s; bridge answer 1.29 s / 1.98 s client-observed over 10 calls (target 1.5 s, **still missed**; the p95 of 10 calls is close to the slowest call, 2.48 s; the bridge function's own duration was 0.17 s / 1.02 s, down from 0.41 s / 4.66 s after the bridge's memory went from 256 to 1769 MB). The investigation p50 is 0.6 s higher than before; no follow-up targeted it and it is within what two runs can vary. Measured properly on 21 December 2026 (66 calls on eval tasks, expired afterwards): Genesys Cloud's own data action test API reported durationMs p50 277 ms and p95 454 ms over 30 calls (29 warm: p50 276 ms, p95 444 ms), so E12's 1.5 s is met for warm calls; the first call after idle took 1.76 s Genesys-side, and the 4 cold starts seen in 66 bridge invocations ran 1.2 to 3.4 s, so a call after idle misses it. The 1.98 s above included the harness's own lookups.
  - Estimated cost: about $0.085 per investigation (input tokens $0.0183, output tokens $0.0027, guardrail $0.0637, AgentCore Runtime $0.0004, Lambda and Step Functions under $0.0001 each), about the same as before.
  - No throttling was reported. Test leftovers: none open afterwards.

**Cost while deployed.** Standard Step Functions, on-demand DynamoDB, Lambda, SQS and the gateway cost nothing idle; the four CloudWatch alarms cost about $0.40 a month. The extra KMS use is in this module's existing key. An AgentCore session bills only while an investigation runs (under a minute). Each investigation is up to the model-turn cap (10 by default; 4 to 5 turns is typical) plus one verifier call, with the caps in the parameters file. A larger `investigation.model_id` costs more per call. When the investigation is on, the investigator and the verifier call an application inference profile (`<prefix>-investigation`, tagged `careconnect:module=04-multi-agent` and `careconnect:purpose=investigation`) that copies the investigation model, so Cost Explorer can show their Bedrock cost once you activate those two tags as cost allocation tags in Billing (about 24 hours). The patient-facing explanation keeps module 12's model. **Optional warm-up ping.** Set `investigation.bridge_warmup_minutes` (1 to 60, default `null` = off) and the apply creates an EventBridge Scheduler schedule (`<prefix>-bridge-warmup`, in its own tagged schedule group) that invokes the bridge every N minutes with the event `{"careconnect_warmup": true}`. The bridge answers it at once (`{"status": "warm"}`): it loads its code and calls nothing, so no EHR, Genesys Cloud, model or task is touched, and it logs an outcome only. The schedule's role may only invoke that one function. Why: the first patient call after a quiet spell took about 1.8 s against about 0.4 s warm (Genesys Cloud data actions time out at about 20 s). It is a ping, not provisioned concurrency: a burst can still start a new execution environment. Cost at 5 minutes: about 8,600 invocations a month, about $0.05 a month at most (Scheduler's free tier covers the schedule; the rest is Lambda time, requests and a few log lines). Before a single demo, `uv run scripts/demo_mode.py --params params/<d>.yaml --apply --expect-records N` also sends one warm-up (the dry run says it would). **Optional budget.** Set `investigation.monthly_budget_usd` and `investigation.budget_alert_email` (both, default `null` = no budget) and the apply creates an AWS Budgets budget (`<prefix>-investigation-monthly`) filtered to the tag `careconnect:module=04-multi-agent`, with an email at 80% and at 100% of the limit. Check AWS Budgets pricing for your account (alerts-only budgets are free at the time of writing, within the account's free allowance). The budget sees cost only after you activate `careconnect:module` as a cost allocation tag in Billing (about 24 hours), and it only alerts. AWS also emails the address a subscription confirmation that must be accepted. Deploying it needs `budgets:ViewBudget`, `budgets:ModifyBudget` and `budgets:TagResource` on the budget. A CloudWatch dashboard (`<prefix>-investigation`) shows investigations by outcome, turns, tokens, duration (p50, p95), reviews, the dead-letter queue and the bridge's latency. Per-investigation cost (an **estimate**, measured 21 December 2026 with the pack's prices read from the AWS Price List API on 20 December 2026, us-east-1, Haiku 4.5): about **$0.086**: guardrail text units $0.064 (257 units), model input $0.018 (16,511 tokens), model output $0.003 (481 tokens), AgentCore Runtime $0.0004 (7.8 s), Lambda under $0.0001, Step Functions under $0.0001. A second run on 21 December 2026 after six follow-ups gave about **$0.085** with the same split. The guardrail is three quarters of it. Check your own Region, model and discounts.

**Where the spec is.** `.kiro/specs/04-evidence-investigation/` (requirements, design, tasks).

## Capability status

| Capability | Status | Path in this module |
|---|---|---|
| Amazon Bedrock AgentCore Runtime, A2A protocol | GA | Built: code-configuration runtime, IAM inbound auth |
| Genesys Cloud AVA tools on Web Services data actions | GA | Built |
| Genesys Cloud AVA native A2A | Announced, not shipped (Nov 2026–Jan 2027) | Adapter `adapters.ava_a2a`: `data_action_bridge` (active); `native_a2a` fails a precondition until it ships |
| Evidence investigation (Step Functions, AgentCore Runtime HTTP, Bedrock, DynamoDB, S3) | GA services; the feature is sandbox-tested with synthetic data | Built and run in one sandbox with synthetic data; off by default; demo only, not production ready (see the section above) |
| Evidence investigation: the review's workitem (Genesys Cloud Task Management, SSM) | GA services; written and unit-tested, not yet run in a sandbox | Built; part of the investigation, so on with it; the workitem calls are unverified against a real org; demo only |
| Evidence investigation: documents through an AgentCore Gateway (MCP) target | GA service; the path is sandbox-tested with synthetic data | Built and run in the same sandbox; `investigation.live_connectors_enabled` is off by default; demo only |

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
