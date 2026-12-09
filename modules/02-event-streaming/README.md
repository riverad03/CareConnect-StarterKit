# 02 · Event streaming & automation

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Let Genesys Cloud push events to your AWS account. Filter and trim them in EventBridge, then react in a Lambda function that is safe to run twice.**

When an agent wraps up a conversation with a CareConnect wrap-up code, Genesys Cloud's **Amazon EventBridge integration** publishes the after-call-work event to a partner event bus in your account. An EventBridge rule lets through only CareConnect codes and rebuilds the event with five fields, so wrap-up notes, phone numbers and addresses never reach your code. The function then creates the follow-up work the scenario defines as **Genesys Cloud workitems**, exactly once, and hands any reminders to a CareConnect event bus for module 10.

Patterns worth copying:

- **Filter and trim at the integration point.** The input transformer is the minimum-necessary rule in four lines of configuration (`infra/acw-rule.json`).
- **Exactly-once effect on at-least-once delivery.** A conditional write claims each wrap-up; per-task records and a workitem external tag let a retry finish the job without duplicating it.
- **Round trip.** A Genesys event drives AWS logic, which puts work back into Genesys Cloud where the care team already works.

**Where Genesys meets AWS:** [`infra/genesys.tf`](infra/genesys.tf#L3-L8), the Amazon EventBridge integration that makes Genesys Cloud publish after-call work to a partner event source in your account.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

**Step 7, event-driven follow-up.** It runs after a conversation from step 1 (module 01) is answered and wrapped up. It reads module 01's participant data (`careconnect.intent`, `careconnect.verified`) and wrap-up codes. Reminders are scheduled and sent by module 10, which subscribes to the `FollowUpPlanned` event this module publishes.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph G["Genesys Cloud org"]
    AG["Agent picks a<br/>CareConnect wrap-up code"] -->|"1"| INT["Amazon EventBridge integration<br/>topic: ...conversation.{id}.acw"]
    API["Platform API<br/>conversations, workitems"]
    WB["Workbin: CareConnect follow-up"]
  end
  subgraph A["Your AWS account"]
    INT -->|"2"| PB["Partner event bus"]
    PB -->|"3. filter + trim"| R["Rule + input transformer"]
    R -->|"4"| F["Lambda followup"]
    F -->|"5"| T[("DynamoDB idempotency<br/>+ KMS key")]
    F -->|"6"| API
    API --> WB
    F -->|"7"| CB["CareConnect bus<br/>FollowUpPlanned"]
    R -.->|"delivery failures"| Q[("SQS DLQ")]
    F -.->|"after 2 retries"| Q
    S["Module 12 secret<br/>Genesys OAuth client"] -.-> F
  end
  CB -.-> M10["Module 10 reminders"]
```

1. The agent submits wrap-up. Genesys Cloud publishes a `v2.detail.events.conversation.{id}.acw` event. The integration subscribes to that topic only.
2. **This is where Genesys Cloud and AWS meet.** The event arrives on the partner event bus named `aws.partner/genesys.com/cloud/<org id>/careconnect-<deployment>-02-events`.
3. The rule matches the Genesys source, the ACW topic and the CareConnect wrap-up code IDs. Its input transformer passes only the event ID, conversation, participant, wrap-up code and time (epoch milliseconds).
4. EventBridge invokes the function asynchronously.
5. The function claims the wrap-up with a conditional write. A duplicate delivery stops here.
6. It reads `careconnect.intent` and `careconnect.verified` from the conversation (and nothing else), then creates one workitem per scenario task in the CareConnect workbin, with a due time and a neutral description that points back to the conversation.
7. If the scenario lists reminders, it publishes `FollowUpPlanned` (IDs, template IDs and send times only) to the CareConnect bus.

Failures: EventBridge retries delivery for up to 24 hours. Lambda retries a failed run twice; each retry resumes where the last stopped. Events that still fail land in the encrypted dead-letter queue.

Contracts: [`schemas/`](schemas/) for the trimmed event, the workitem body and `FollowUpPlanned`, with examples.

## Prerequisites

**Genesys Cloud org**
- The Amazon EventBridge integration (Admin > Integrations; install it from AppFoundry if it isn't listed).
- Task Management (workitems, workbins, worktypes).
- An OAuth client (client credentials) that can manage integrations, workbins and worktypes, view conversations and create workitems. The function reuses it at runtime (see Capability status).
- Wrap-up codes on the queues your agents answer. In the CareConnect repo, module 01 creates them.

**AWS account:** permission to create EventBridge buses and rules, Lambda functions, DynamoDB tables, SQS queues, KMS keys, IAM roles, CloudWatch log groups and SSM parameters. The partner event source appears in the Region you deploy to.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2 (the deploy waits for the partner event source with it), Python 3.12 (via uv).

**Other modules:** [12-governance](../12-governance/) for the Genesys OAuth secret, in the same deployment, or set `genesys_secret_arn` and `genesys_secret_kms_key_arn` yourself. [01-front-door](../01-front-door/) is optional: it owns the wrap-up codes in the journey. Without it, set `wrapup_code_ids` to codes you already have, or leave it unset and the module creates its own stand-in codes and a small queue (see "Try it on its own").

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown. In the CareConnect repo the order is 12 → set the secret → 08 → load → 01 → 02.

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 02-event-streaming
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/02-event-streaming/infra init
terraform -chdir=modules/02-event-streaming/infra apply
```

Apply takes 1–2 minutes, most of it waiting for Genesys Cloud to create the partner event source.

**From a copy of this folder:** copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars`, fill in your org, Region, wrap-up code IDs, secret and the follow-up configuration, export the `GENESYSCLOUD_*` variables, then `terraform -chdir=infra init && terraform -chdir=infra apply`.

## Try it

1. Open module 01's test page and start a chat. Verify as the persona, ask for a refill, and let the conversation route to **CareConnect Patient Services (<deployment>)**. If module 03 is deployed, ask the assistant for a person after verification (the `patient_asked` handoff goes to Patient Services), or apply module 01 with `-var frontdoor_self_service=false`. Otherwise the AVA completes the refill and ends the chat, so no agent can wrap it up.
2. Answer it as your demo agent, end the conversation and pick the wrap-up code **Refill requested (<deployment>)**.
3. Within a few seconds, open **Task Management > Workbins > CareConnect follow-up (<deployment>)**. Expected: a workitem "Confirm the refill reached the pharmacy", due 24 hours after the wrap-up, whose description names the conversation.
4. Check the function's log group. Expected: `workitem_created` and `followup` records with IDs and outcomes only.
5. Wrap up a second conversation with **General inquiry**. Expected: nothing happens; the rule doesn't even invoke the function.

Automated version: `tests/sandbox/test_step7.py` (see its docstring). It waits while you wrap up one conversation, checks the workitem, then replays the same event and checks no second workitem appears.

## Try it on its own

**Try set:** the foundation (12 and 08) plus module 02. Module 01 is optional. When its wrap-up codes aren't deployed and `wrapup_code_ids` isn't set, module 02 creates stand-ins (`infra/standins.tf`): one wrap-up code per follow-up key that creates tasks or reminders, named after the key ("<Key Title> (<deployment>)"), and a queue **CareConnect Follow-up (<deployment>)** that uses them. It publishes the queue's ID as `try_queue_id`. With module 01 present, no stand-ins are created and `try_queue_id` is `none`.

If you deploy module 01 later in the same deployment, destroy module 02 first, then deploy 01 and re-deploy 02. Otherwise module 01 may fail to create wrap-up codes with the same names as the stand-ins.

Deploy the try set (it skips modules already deployed and asks before each apply):

```bash
uv run scripts/try.py 02-event-streaming --params params/<deployment>.yaml
```

Send sample input, from this folder. The driver doesn't need the `GENESYSCLOUD_*` variables: it uses the function's own OAuth client (module 12's secret).

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m followup.try_it --deployment <deployment> --region <aws-region> [--wrapup-key <key>] [--conversation-id <id>]
```

The function creates workitems on a real conversation, so the driver needs one. Without `--conversation-id` it creates a callback on the stand-in queue (`POST /api/v2/conversations/callbacks`). The queue has no members, so the callback waits and nobody is dialed; its number is a made-up one in the 555-01xx range kept for fiction. With `--conversation-id`, it uses a conversation from your org (its agent participant, if it has one) and never disconnects it.

Then it replays the trimmed after-call-work event the rule passes on: `schemas/examples/acw_event.ok.json` with the real conversation and participant IDs, a wrap-up code ID from the function's own configuration (`--wrapup-key`, default the first key that creates tasks) and the current time, validated against `acw_event`. It invokes the function as EventBridge does, then reads the function's table. Expected output: the conversation ID, `function: created (wrap-up key <key>, participant <id>)`, the workitem IDs, and `FollowUpPlanned published: yes` (or `no` for a key without reminders). At the end it disconnects its callback if it's still waiting. Open **Task Management > Workbins > CareConnect follow-up (<deployment>)** to see the workitems. The driver prints IDs, outcomes and counts only.

Your AWS identity needs `ssm:GetParametersByPath`, `lambda:GetFunctionConfiguration` and `lambda:InvokeFunction` on the function, `dynamodb:Query` on its table (with `kms:Decrypt` on the module's key), and `secretsmanager:GetSecretValue` on module 12's Genesys secret. The OAuth client needs to create and disconnect callbacks on the queue and view conversations, on top of this module's prerequisites.

**Left behind:** the workitems the driver created stay in the workbin. Delete them by the IDs printed (see Teardown) before `terraform destroy`. The stand-in codes and queue are removed by `destroy`.

**Billable while deployed:** the KMS key (about $1 a month, see Cost). A driver run is a few requests, fractions of a cent.

**Participant data it reads:** `careconnect.intent` and `careconnect.verified` (module 01). The driver's own conversation has neither, so its workitem says intent `unknown`, not verified.

## Adapt it to your use case

- **Change the follow-up work:** in the CareConnect repo, edit `journey/<pack>/steps/7-follow-up.yaml`. Each wrap-up code key has a display name, `tasks` (id, title, `due_in_hours`) and `reminders` (template, `send_after_hours`). Codes with neither don't invoke the function. `unknown_wrap_up_code` sets what happens to a wrap-up code that isn't in the scenario (only `ignore` in v1).
- **Use your own wrap-up codes:** set `wrapup_code_ids` to map scenario keys to your codes' IDs, and skip module 01.
- **Route the workitems:** set `default_queue_id` and `assignment_enabled = true` on the worktype in `infra/genesys.tf`, so tasks go to agents instead of waiting in the workbin.
- **React to other events:** add topics to `topic_filters`, add a rule (copy `acw-rule.json`) and a target. Keep each transformer to the fields its target needs.
- **Consume FollowUpPlanned:** add a rule on the `careconnect-<deployment>-02-followup` bus matching `source: careconnect.followup`. Delivery is at least once: dedupe on `conversation_id` + `participant_id`.
- **Inspect and redrive failures:** `aws sqs receive-message --queue-url $(terraform -chdir=infra output -raw dlq_url)` shows failed events (IDs only). Fix the cause, then send each message body back with `aws lambda invoke --function-name <function> --invocation-type Event --payload file://message.json`. It's safe to redrive an event that partly succeeded.

## Teardown

```bash
terraform -chdir=infra destroy
```

This removes the integration, the workbin and worktype, both buses, the rule, the function, the table, the queue, the stand-in wrap-up codes and queue (if they were created) and the SSM parameters. Destroying the integration makes Genesys Cloud delete the partner event source. Workitems the demo created are deleted with the workbin's worktype only if none remain: the sandbox test deletes its own, otherwise delete them in Genesys Cloud first if `destroy` reports the worktype is in use. That includes the workitems `followup.try_it` created: delete each by the ID it printed (`DELETE /api/v2/taskmanagement/workitems/<id>`, or in the workbin). The KMS key is scheduled for deletion after 7 days. Tear down module 02 before module 01. Then confirm:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module 02-event-streaming
```

The scan also checks for leftover partner event sources, which can't be tagged.

## Cost

Idle cost is about **$1 per month** for the KMS key. EventBridge, Lambda, DynamoDB on-demand, SQS and SSM standard parameters charge per request, which is fractions of a cent per demo. Partner events from Genesys Cloud are billed at EventBridge's custom-event rate. Genesys Cloud usage (workitems, the integration) comes under your org's licensing.

## Capability status

Everything here is generally available: the Amazon EventBridge integration, Task Management, CX as Code and the AWS services. No adapters.

**Demo-only shortcuts:**
- The function uses the same OAuth client that deploys the module. In production, give it a dedicated client whose role has only Conversation > Communication > View and Task Management > Workitem > Add and View.
- Workitems aren't routed; they wait in the workbin.
- The table has no point-in-time recovery, and the logs keep 7 days.

## Optional connectors

None.

## Related Genesys blueprints

- [Write Analytics Detail Events to S3](https://developer.genesys.cloud/blueprints/aws-eventbridge-analytics-detail-events-blueprint/) (EventBridge integration with CX as Code).
- [Introduction to the Genesys Cloud and Amazon EventBridge integration](https://developer.genesys.cloud/blog/2022-07-29-intro-aws-eventbridge/).
- [Amazon EventBridge integration](https://developer.genesys.cloud/notificationsalerts/notifications/event-bridge) on the Developer Center.
