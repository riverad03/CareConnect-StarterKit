# 03 · Agentic self-service

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Give a Genesys Cloud Agentic Virtual Agent tools that reach your AWS backend, and let the backend, not the model, enforce the rules that matter.**

After the front door verifies a patient, a Genesys Cloud **Agentic Virtual Agent (AVA)** renews prescriptions and books appointments. It uses module 08's EHR data actions, reads every change back, and asks for a clear yes. Anything else goes to a person, with a note the person can read: a request it can't handle, a request for a human, or a red-flag symptom.

Patterns worth copying:

- **The AVA as code.** The AVA, its version and its publication are CX as Code resources. Its role, instructions, tool texts, messages and guardrails come from the scenario pack, so another story means another YAML file, not new code.
- **The backend holds the line.** A record changes only when module 08's `confirm_change` gets `patient_confirmed: true` for a one-time confirmation it issued. The prompt asks the AVA to confirm only after a yes, but the rule is enforced in the EHR.
- **Inputs from the flow, not the patient.** The flow passes the patient reference and conversation ID as the AVA's Start Context. Both are opaque, short-lived IDs, never patient data, and the AVA is told never to repeat them. A typed-in value gets nothing: module 08 accepts only a live verification session reference.
- **A handoff the flow can act on.** The AVA's `request_handoff` tool writes the route and a short note to the conversation's participant data. The calling flow reads it after the AVA exits and transfers there. Red flags always go to the nurses.

**Where Genesys meets AWS:** [`src/handoff/handler.py`](src/handoff/handler.py#L12-L15), the `request_handoff` function the AVA's data action calls, which writes the route back to the conversation for the calling flow.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

**Step 2, agentic self-service.** Module 01 verifies the patient on web messaging and detects what they want. For a refill or a booking, it hands them to module 03's AVA. Module 05 (orchestration) triages red-flag handoffs.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph G["Genesys Cloud org"]
    M01["Module 01 inbound message flow<br/>(verification unchanged)"] -->|"1. verified + self-service intent"| BF["Module 03 bot flow"]
    BF -->|"2. patient_ref, conversation_id, intent_id, procedure_id (Start Context)"| AVA["AVA<br/>wording from the scenario pack"]
    AVA -->|"3. data actions"| DA["Module 08 EHR actions<br/>prepare_* / confirm_change"]
    AVA -->|"4. request_handoff"| HA["Handoff data action"]
    M01 -->|"6. transfer or end"| Q["Queues (module 01)"]
  end
  subgraph A["Your AWS account"]
    DA --> EHR["Module 08 API + EHR store<br/>confirmation enforced"]
    HA -->|"shared key"| API["API Gateway"] --> L["Lambda handoff"]
    L -->|"5. careconnect.handoff_route"| PD["Platform API<br/>participant data"]
  end
  PD -.-> M01
```

1. Module 01's inbound message flow runs its front door bot as before. For a verified patient whose intent is one of the scenario's self-service intents, it calls module 03's bot flow.
2. The bot flow calls the AVA with the patient reference, the conversation ID and, from module 01, the detected intent ID and procedure ID (empty when unknown) as its Start Context (`patient_ref`, `conversation_id`, `intent_id`, `procedure_id`; Genesys Cloud requires an underscore in each name and a separate primitive type for each). The flow supplies all four: the patient can't type or override them, and no patient text is passed. The scenario's AVA instructions say what to do with them: start on the intent at once, and for a procedure ID go straight to the check, so the patient asks once. Module 01's bot flow must be re-applied after this module, because module 01 only passes the new inputs once this bot flow accepts them. See [Start Context](https://help.genesys.cloud/articles/configure-the-start-and-exit-behavior-of-an-agentic-virtual-agent/).
3. **This is where Genesys Cloud's AVA meets AWS.** The AVA's tools are module 08's Web Services data actions, which call module 08's API in AWS: list medications, slots or report status, prepare a change, and confirm it after a yes.
4. To hand off, the AVA calls `request_handoff` with a category from the scenario and a short note.
5. The handoff function maps the category to a queue (red flags go to the nurses) and writes `careconnect.handoff_route`, `_category` and `_summary` to the conversation through the Platform API. The note goes only to Genesys Cloud. It's never stored or logged in AWS.
6. After the AVA exits, module 01's flow reads the route. If it's set, the flow transfers there. If the AVA finished the task, it ends the chat. Anything else falls back to the queue the front door chose.

Contracts: [`schemas/`](schemas/) for `request_handoff`. Module 08's schemas define the EHR tools.

**Which tools the AVA gets.** The module knows a fixed set of module 08 tools: `get_patient_context`, `list_active_medications`, `prepare_medication_request`, `list_available_slots`, `prepare_appointment`, `list_diagnostic_reports`, `prepare_communication_request` and `confirm_change`, plus its own `request_handoff`. The AVA gets exactly the ones the scenario words in `ava_spec.tools`, and only the input and output types those tools use. `get_patient_context`, `confirm_change` and `request_handoff` are always needed. The plan fails if the scenario words a tool the module doesn't know, or one module 08 has no data action for (configure the feature in the scenario's step 2 and re-apply module 08). `request_topics` lists the topic IDs the AVA may pass to `prepare_communication_request`; it's needed only when the scenario words that tool. With module 04, the delegated check tool is added as before. When module 04's optional evidence investigation is on and the scenario words `investigation_ava`, the check tool calls module 04's version 2 data action (`check_v2_action_id`, which can answer pending review) and a second tool, named in `investigation_ava.result_tool.name` (`get_investigation_result` in the health pack), asks again about an earlier check by its `task_id` (a handle only; module 04 also requires the verified `patient_ref` to belong to that task). Both tools return module 04's `InvestigationCheckResult`: `status`, `determination`, `reason_code`, a fixed `message`, `message_id`, `task_id`, `case_offer` and `needs_person`. `needs_person` is true when the check ended with no answer and a person should take over: a review that was opened for an unknown result (nothing found), or an unresolved, failed or expired check. The scenario's AVA instructions say what to do then (in the health pack, hand off with the category the pack routes to a queue); module 03 only exposes the field. With the investigation off, or `investigation_ava` unset, the AVA keeps the version 1 check and gets no second tool.

## Prerequisites

**Genesys Cloud org**
- **Agentic Virtual Agent** (AVA), and Architect digital bot flows with Virtual Agent enabled.
- Web Services Data Actions, and an OAuth client (module 12's) that can manage integrations, data actions, AVAs and flows, view conversations and set participant data.
- An AVA must be ProductionReady before a flow can use it. The module publishes it.

**AWS account:** permission to create API Gateway HTTP APIs, Lambda functions, Secrets Manager secrets, KMS keys, IAM roles, log groups and SSM parameters.

**Local tools:** Terraform ≥ 1.9, uv.

**Other modules:**
- [12-governance](../12-governance/), for the Genesys OAuth secret;
- [08-ehr-data](../08-ehr-data/), with its write actions on and not secure (`ehr.write_operations: true`, `ehr.secure_write_actions: false`). Genesys Cloud doesn't let digital bot flows, where the AVA runs, call secure data actions. The trade-off: Genesys Cloud keeps those actions' inputs and outputs in its flow execution history. With synthetic data that's acceptable for the demo;
- [01-front-door](../01-front-door/), which calls this module's bot flow when it's deployed. Deploy module 03 first, then module 01.
- Optional: [04-multi-agent](../04-multi-agent/) (step 3). When it's deployed with the same deployment name, the AVA also gets module 04's delegated check (an A2A agent behind a data action) and module 08's `prepare_case`, and handles the scenario's step 3 intents. Module 08 needs its step 3 inputs (the `prepare_case` action). Without module 04, nothing changes. With module 04's optional evidence investigation switched on, module 04 also publishes a version 2 check action and a result action (otherwise it publishes `-` for them). If the scenario also words them (`steps/3-multi-agent.yaml#investigation.ava`, passed as `investigation_ava`), the AVA's check tool then calls the version 2 action, a second tool (`get_investigation_result`) asks again about an earlier check, and the investigation instructions replace the version 1 ones. A pending, needs-info or unresolved answer is fixed wording and never an answer. **Rollback order:** this module first, then module 04. Unset `investigation_ava` and re-apply this module (the AVA returns to the version 1 check), then switch module 04's investigation off. Doing it the other way round leaves the AVA pointing at actions that no longer exist.
- Without modules 12 and 08 in the same deployment, set these Terraform variables yourself: `genesys_secret_arn` and `genesys_secret_kms_key_arn` (instead of module 12's secret), and `ehr_data_actions` (`ids` and `names` maps per operation, and `write_operations_enabled`, instead of module 08's data actions).

## Deploy

In the CareConnect repo the order is 12 → set the secret → 08 (with writes on) → load → 04 (optional, step 3) → 03 → 01. Re-apply 03 after deploying module 04, so the AVA gets its tool. To remove module 04, destroy 03 first (see module 04's Teardown).

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 03-agentic-self-service
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/03-agentic-self-service/infra init
terraform -chdir=modules/03-agentic-self-service/infra apply
# then (re)apply module 01, so its flow calls the AVA
```

**From a copy of this folder:** copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars`, write your own assistant and routing, export the `GENESYSCLOUD_*` variables, then run `terraform -chdir=infra init && terraform -chdir=infra apply`.

## Try it

1. Open module 01's web messaging page and say "I need to refill my prescription". Use made-up details only: answer the verification with a synthetic patient (for example the persona in `journey/careconnect-health/organization.yaml`).
2. The assistant says it's automated, lists the patient's medications and asks which one. Pick one.
3. It reads the request back and asks for a yes or no. Say "maybe": nothing happens. Then say "yes": it confirms.
4. In a new chat, ask to book "a primary care visit", choose a time and confirm.
5. In another chat, mention "chest pain". The chat goes to the Nurse Line at once, and the agent sees the AVA's note in the participant data.
6. With module 04 deployed: ask "Does my knee MRI need approval?". The assistant tells you the result (from module 04's agent, labeled AI-generated). For a result that needs approval, it offers a person to follow up; say yes to the summary, and module 08 opens a benefits case. Automated version of this step: `messaging_evals.py ... --suite step3` (below).

Automated version (E7, E8 and E10, about an hour each; E8 is step 4 triage and needs module 05; step3 needs module 04):

```bash
uv run --with websockets scripts/release/messaging_evals.py --deployment <deployment> --region <aws-region> --genesys-region <genesys-region> --suite e7
uv run --with websockets scripts/release/messaging_evals.py --deployment <deployment> --region <aws-region> --genesys-region <genesys-region> --suite e8
uv run --with websockets scripts/release/messaging_evals.py --deployment <deployment> --region <aws-region> --genesys-region <genesys-region> --suite e10
uv run --with websockets scripts/release/messaging_evals.py --deployment <deployment> --region <aws-region> --genesys-region <genesys-region> --suite step3
```

## Try it on its own

**Try set:** the foundation (12 and 08) plus 01 and 03 (`try.also_deploy`). The channel is the lesson: the AVA is reached only through module 01's web messaging front door, which verifies the patient and hands over the conversation. A driver can't stand in for that, so the driver chats through the real channel.

Module 08 needs its write data actions for the AVA's tools, not marked secure (digital bot flows can't call secure data actions): `ehr.write_operations: true` and `ehr.secure_write_actions: false` in the parameters file (`try.dependency_params`). `scripts/try.py` stops and prints the YAML to add when the file doesn't have them. When 08 is already deployed without them (its `write_operations_enabled` output isn't `true`), it stops and prints the settings and the commands to re-apply 08 first.

Deploy the try set (it skips modules already deployed and asks before each apply). It also writes `.build/try-script.json` in this folder from the scenario pack (the persona's verification answers and a first request), git-ignored, and prints only its path:

```bash
uv run scripts/try.py 03-agentic-self-service --params params/<deployment>.yaml
```

Then, from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m handoff.try_it --deployment <deployment> --region <aws-region> --genesys-region <genesys-region> \
  --script .build/try-script.json
```

From a copy of this folder, write the script yourself: a JSON list of lines the guest types, in order (an opening, the front door's verification answers for a synthetic patient in your data, then a request the AVA handles). Synthetic data only.

The driver reads module 01's web messaging deployment ID and inbound message flow ID from SSM (`/careconnect/<deployment>/01-front-door/web_deployment_id` and `inbound_flow_id`, driver-only reads), opens a guest session the way the Messenger does (`src/handoff/guest.py`, a copy of module 01's), and sends each line after the bot's reply to the one before. Then it finds the web messaging conversation that started with the session in module 01's inbound message flow, which is where that deployment routes (an analytics query on `mediaType`, `messageType` and `flowId`), and reads `careconnect.journey_step` from it with module 12's OAuth client. Expected output: the deployment ID, `turns answered: <n> of <n>` and `conversation <id>: AVA reached: yes (journey step 2)`. If someone else chats on the same deployment in the same seconds, the driver says how many conversations started and reads the earliest: check the ID it prints. It never prints the script or any reply.

Your AWS identity needs `ssm:GetParametersByPath` and `secretsmanager:GetSecretValue` on module 12's Genesys secret. The OAuth client needs to query conversation details (analytics) and view conversations.

**Billable while deployed:** the KMS keys and secrets of the try set (see Cost here and in modules 12, 08 and 01). A chat is a few requests and AVA turns (see Cost).

**Participant data it reads:** `careconnect.journey_step` (module 01), in the driver only. The module writes `careconnect.handoff_route`, `careconnect.handoff_category` and `careconnect.handoff_summary`.

## Adapt it to your use case

- **Your assistant:** `steps/2-self-service.yaml#ava` in your scenario pack (role, instructions, tool texts, messages, guardrails).
- **Which tools it has:** word a tool in `ava_spec.tools` to give it to the AVA; leave it out to remove it. For `prepare_communication_request`, set `request_topics` (in the repo: `steps/2-self-service.yaml#communication_requests.topics`) and its `topic_id` text in `ava_spec.input_types`.
- **Which requests reach it, and where handoffs go:** `self_service` (intents, handoff categories, routes to module 01 queue keys).
- **More tools:** add a data action, then a `tool_shapes` entry and its types in `infra/ava.tf`, and its wording in the scenario.
- **A delegated tool from another module:** `delegated_tool_shapes` in `infra/ava.tf` shows the pattern. The tool appears only when the other module has published its data action in SSM, and its name and wording come from the scenario (`steps/3-multi-agent.yaml#ava`).

## Teardown

```bash
terraform -chdir=modules/01-front-door/infra apply -var frontdoor_self_service=false   # first, so module 01's flow stops calling this one (or destroy 01)
terraform -chdir=modules/03-agentic-self-service/infra destroy
```

This removes the AVA and its versions, the bot flow, the handoff data action and integration, the credential, the API, the function, the secret and the SSM parameters. The KMS key is scheduled for deletion after 7 days. Then confirm:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module 03-agentic-self-service
```

## Cost

Idle cost is about **$1.40 per month**: the KMS key ($1) and the shared-key secret ($0.40). API Gateway and Lambda are billed per request, a fraction of a cent per conversation. The AVA comes under your Genesys Cloud licensing.

## Capability status

The GA path is built and active: Genesys Cloud AVA (APT-2) with Web Services data actions, CX as Code. **Adapter:** `adapters.ava_mcp` stays `lambda_data_actions`. AVA calling tools through Amazon Bedrock AgentCore Gateway over MCP is built when AVA's expanded MCP connectivity ships (`BUSINESS_INTENT.md` Section 6.2).

**Demo-only shortcuts:**
- The shared key is in Terraform state (local, git-ignored). Rotate it with `terraform apply -replace=random_password.api_key`.
- Module 08's write actions are not secure, so Genesys Cloud keeps their inputs and outputs in flow execution data.
- The AVA says it's automated and never diagnoses. Genesys-hosted models use Genesys guardrails and the AI Control Plane, and the tools return only the fields the AVA needs.
- With real patient data, this needs BAAs with AWS and Genesys, HIPAA-eligible services and your own compliance review. CareConnect makes no compliance claim.

## Optional connectors

None.

## Related Genesys blueprints

- [Agentic Virtual Agents](https://help.mypurecloud.com/?p=294040) in the Genesys Cloud Resource Center.
- [Web Services Data Actions](https://help.mypurecloud.com/articles/about-web-services-data-actions-integration/).
