# 05 · Adaptive orchestration (triage)

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered. The triage rules are fictional and are not clinical guidance.

## What this demonstrates

**Let a Genesys Cloud workflow hand a routed conversation to an AWS Step Functions workflow, and bring the result back as conversation data the agent can see.**

When a conversation enters the triage queue (the scenario's Nurse Line), a process automation trigger starts an Architect workflow. The workflow calls one data action, `run_triage`, with the conversation ID. On the AWS side, a Step Functions state machine reads what the patient said, sets an urgency level from the scenario's rules, asks Amazon Bedrock for a short note for the nurse, and writes the level, the reasons and the note to the conversation. It also raises the conversation's routing priority.

Patterns worth copying:
- **Workflow as the GA stand-in for Orchestrator.** The trigger and workflow are CX as Code resources. When Genesys Cloud Orchestrator is GA, it replaces them through the `adapters.orchestrator` flag; the AWS side stays the same.
- **Rules decide, the model writes.** The level comes from a plain phrase match against `rules/triage.yaml` and `rules/red-flags.yaml`. The model only writes the note, through module 12's PHI guardrail, labeled AI-generated, and is told the level was set by rules.
- **Triage can only add.** The patient is already queued for a nurse when triage starts. If any step fails, the state machine still publishes the highest level, marked "triage unavailable". Triage never takes a patient out of a nurse's queue.
- **The workflow never handles patient text.** It sends only the conversation ID. The state machine reads the patient's own chat messages directly from Genesys Cloud, leaves out their answers to the front door's identifier questions, and never logs or stores the text.

**Where Genesys meets AWS:** [`infra/genesys.tf`](infra/genesys.tf#L3-L7), the `run_triage` Web Services data action that the Architect workflow calls with the conversation ID, sending it to API Gateway and the entry function.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

**Step 4, adaptive orchestration.** Patients reach the Nurse Line two ways: module 01's front door routes a symptom report there, and module 03's AVA hands off a red-flag symptom there. Module 05 triages both before the nurse answers. The nurse sees the result on the interaction (and in module 09's app, when deployed).

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph G["Genesys Cloud org"]
    IN["Module 01 front door<br/>or module 03 AVA handoff"] -->|"1. transfer"| Q["Triage queue (module 01)"]
    Q -->|"2. acd.start event"| T["Process automation trigger<br/>(match: queueId)"]
    T --> WF["Architect workflow<br/>(Orchestrator adapter: GA path)"]
    WF -->|"3. run_triage(conversation_id)"| DA["Web Services data action"]
    PD["Participant data careconnect.triage_*<br/>+ routing priority"] -.->|"6. nurse sees level, reasons, AI summary"| Q
  end
  subgraph A["Your AWS account"]
    DA -->|"shared key"| API["API Gateway"] --> EN["Lambda triage-entry"]
    EN -->|"4. StartSyncExecution"| SM["Step Functions Express"]
    SM --> GA["Gather"] --> DE["Decide<br/>(scenario rules)"] --> SU["Summarize<br/>(Bedrock + PHI guardrail)"] --> RE["Record<br/>(DynamoDB, IDs only)"] --> PU["Publish"]
    GA -.->|"fail safe: highest level"| RE
  end
  GA -->|"read"| PAPI["Platform API"]
  PU -->|"5. write"| PD
```

1. Module 01 (or module 03's AVA) transfers the conversation to the triage queue.
2. The conversation entering the queue fires the trigger (`v2.detail.events.conversation.{id}.acd.start`, matched on the queue ID), which starts the workflow.
3. The workflow calls `run_triage` with the conversation ID. The data action sends a shared key, checked by the entry function.
4. The entry function runs the Express state machine synchronously:
   - **Gather** reads `careconnect.intent`, `patient_ref`, `reason_code`, `handoff_category` and `handoff_summary`, and for web messaging the patient's own messages (not their answers to identifier questions). Voice calls, which module 01 also routes to the Nurse Line, are triaged from participant data only (no transcript), so their level comes from the intent, reason code or defaults.
   - **Decide** matches the scenario's rules: red flags give the highest level, phrase rules the next, otherwise the default for the intent or handoff category.
   - **Summarize** makes a governed Bedrock call. If it's blocked or fails, the nurse gets a fixed "no summary" text.
   - **Record** stores IDs, the level, rule IDs and outcomes (no text) for 7 days.
5. **Publish** writes `careconnect.triage_level`, `_level_label`, `_reasons`, `_summary` and `_status` to the customer participant, and sets the routing priority from the level.
6. The nurse answers with the result on the conversation.

## Prerequisites

- Module **12-governance** (Genesys OAuth secret, PHI guardrail, model, AI audit log) deployed with the same deployment name. Or set `genesys_secret_arn` and `genesys_secret_kms_key_arn` yourself (instead of module 12's secret; the guardrail, model and AI audit log still come from module 12).
- Module **01-front-door** is optional: in the journey it owns the triage queue and sends conversations to it. Without it, set `nurse_queue_id` to a queue you already have, or leave it unset and the module creates its own empty stand-in queue, **CareConnect Triage (<deployment>)** (see "Try it on its own"). Module **03** is optional too: without it, only front-door symptom reports reach the queue.
- The Genesys OAuth client (module 12's) needs, in addition to what module 01 uses: Architect workflow and process automation trigger permissions, integrations and data actions, conversation participant attributes, message conversations (read), and routing conversation priority. Checked in the sandbox org on 15 Nov 2026.
- Amazon Bedrock access to module 12's model in your Region.
- Terraform 1.9+, AWS credentials for the account, and `scripts/genesys_env.sh` (or the `GENESYSCLOUD_*` variables) for Genesys Cloud.

## Deploy

```bash
# from the repo root, after 12, 08, 03 (optional) and 01 (optional)
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 05-orchestration
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/05-orchestration/infra init
terraform -chdir=modules/05-orchestration/infra apply
```

**From a copy of this folder:** copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars` and fill it in, export the `GENESYSCLOUD_*` variables, then `terraform -chdir=infra init && terraform -chdir=infra apply`.

## Try it

1. Open module 01's web messaging test page and type a symptom, for example "I've had a high fever for two days". Verify with a synthetic patient.
2. In Genesys Cloud, go on queue for the Nurse Line and answer. The interaction's participant data shows `careconnect.triage_level` (`urgent`), the reason ("high fever") and an AI-labeled note.
3. Try a red flag ("I have chest tightness"): the level is `emergency` and the conversation's priority is raised.
4. Run the E8 set: `uv run --with websockets==15.0.1 scripts/release/messaging_evals.py --deployment <d> --region <aws-region> --genesys-region <genesys-region> --suite e8`. It prints progress every 2 minutes.

## Try it on its own

**Try set:** two tiers.

- **Tier 1:** the foundation (12 and 08) plus module 05. Module 01 is optional. When its queue isn't deployed and `nurse_queue_id` isn't set, module 05 creates a stand-in queue (`infra/standins.tf`), **CareConnect Triage (<deployment>)**, with no members, so the trigger has a queue to watch. With module 01 present, no stand-in is created.
- **Tier 2:** the foundation plus 01 and 05. A real message conversation in the triage queue is the lesson: it shows the trigger, the workflow and the state machine writing the result to the conversation.

Deploy the try set (it skips modules already deployed and asks before each apply):

```bash
uv run scripts/try.py 05-orchestration --params params/<deployment>.yaml
```

Send sample input, from this folder:

```bash
# Tier 1: one governed triage note
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m triage.try_it --deployment <deployment> --region <aws-region>

# Tier 2: triage a message conversation waiting in the triage queue
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m triage.try_it --deployment <deployment> --region <aws-region> --conversation-id <id>
```

**Tier 1** invokes the steps function's AI entry point with `schemas/examples/ai_entry_point.request.ok.json`, its text replaced by a short synthetic sample written for the driver (made-up details only), and validated. The function matches the scenario's rules and asks Amazon Bedrock for the nurse's note through module 12's PHI guardrail. Expected output: `guardrail: none; ai_generated: yes; record: <id>` and `note: <n> characters (AI-generated, not shown)`. Find the record by its ID in module 12's AI audit log group. Tier 1 needs no Genesys Cloud channel and no queue.

**Tier 2** needs a web messaging conversation in the triage queue: open module 01's test page, describe a symptom and verify with a synthetic patient, then copy the conversation ID from Genesys Cloud. The driver invokes the entry function exactly as API Gateway delivers the `run_triage` data action's request (payload 2.0, with the shared key read from the function's own API key secret), with `schemas/examples/run_triage.input.ok.json` and that conversation ID. Expected output: `conversation <id>: triage ok; level <level>`. The interaction's participant data then shows the `careconnect.triage_*` keys. The trigger already triaged the conversation when it entered the queue, so this is a second run of the same path. The driver prints IDs, outcomes and counts only.

Your AWS identity needs `ssm:GetParametersByPath`, and `lambda:InvokeFunction` on the steps function (tier 1) or, for tier 2, `lambda:GetFunctionConfiguration` and `lambda:InvokeFunction` on the entry function and `secretsmanager:GetSecretValue` on its API key secret (with `kms:Decrypt` on the module's key).

**Left behind:** one AI audit record per tier 1 run (module 12's log group, its retention) and, for tier 2, one triage record in the module's table (7 days). The stand-in queue is removed by `destroy`.

**Billable while deployed:** the KMS key and the secret (see Cost). A tier 1 run is one short Bedrock call, fractions of a cent.

**Participant data it reads:** tier 2 reads `careconnect.intent`, `careconnect.patient_ref`, `careconnect.reason_code`, `careconnect.handoff_category` and `careconnect.handoff_summary` (modules 01 and 03), and writes the `careconnect.triage_*` keys. Tier 1 reads none.

## Adapt it to your use case

- **Levels and rules** are in `journey/<pack>/rules/triage.yaml` (levels with labels and routing priorities, phrase rules, defaults by intent, handoff category and front-door reason code (`defaults.reason_codes`), the queue) and `rules/red-flags.yaml`. Changing them needs no code change.
- **The note's prompt and fixed texts** are in `journey/<pack>/prompts/triage.yaml`.
- **Another queue:** set `queue` in `triage.yaml` to another module 01 queue key.
- **More context:** add fields to the Gather step. Keep to the minimum the decision and the note need.

## Teardown

```bash
terraform -chdir=modules/05-orchestration/infra destroy
```

Destroy module 05 before module 01: the trigger points at module 01's queue. The stand-in queue **CareConnect Triage (<deployment>)**, if it was created, is removed with the module. If you deploy module 01 after module 05 in the same deployment, re-apply module 05: the trigger moves to module 01's queue and the stand-in is removed. Then run `uv run scripts/release/teardown_scan.py --deployment <d> --region <aws-region> --module 05-orchestration` (E15).

## Cost

Idle cost is close to zero: API Gateway, Lambda, Step Functions Express and DynamoDB on-demand bill per use, plus one KMS key (about $1 a month) and one secret (about $0.40 a month). Each triage makes one short Bedrock call (about 300 input and 100 output tokens).

## Capability status

| Capability | Status | Used here |
|---|---|---|
| Architect workflows, process automation triggers | GA | Yes (default path) |
| Genesys Cloud Orchestrator | Expected GA February–April 2027 | No. `adapters.orchestrator: orchestrator` is refused until it's built |
| Contextual Intelligence | GA; no public API or Architect action found (checked 15 Nov 2026) | No. Context is passed as participant data |
| Step Functions Express, Bedrock Guardrails | GA | Yes |

## Optional connectors

None.

## Related Genesys blueprints

- [Triggers overview](https://developer.genesys.cloud/platform/process-automation/) in the Genesys Cloud Developer Center.
- [Use triggers to process participant attributes](https://developer.genesys.cloud/blueprints/process-participant-attributes-event-triggers-blueprint/), a Genesys blueprint with the same trigger-to-workflow pattern.
- [Web Services Data Actions](https://help.mypurecloud.com/articles/about-web-services-data-actions-integration/).
