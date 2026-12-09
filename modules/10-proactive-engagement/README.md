# 10 · Proactive engagement

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Schedule work in AWS with EventBridge Scheduler, and let Genesys Cloud deliver it: AWS decides when, Genesys Cloud owns the channel.**

When module 02 plans follow-up reminders after a wrap-up, this module turns each one into a one-time EventBridge Scheduler schedule. When a schedule fires, a function fills in the reminder text and hands it to Genesys Cloud, which delivers it **without an agent**: an agentless open message (the default), an agentless outbound voice call that reads the reminder or leaves a voicemail, or an agentless SMS.

Patterns worth copying:

- **Hand off identity, not data.** Reminders go out days later, long after the 60-minute verification session expires. Within seconds of wrap-up, the module swaps the session for a narrow 7-day *follow-up grant* from module 08, which can return only a first name and a phone number. Schedules and tables hold IDs only.
- **Exactly once, in layers.** Each layer catches a different duplicate:
  - Schedule names are derived from the reminder itself, so a duplicate event can't add a second *pending* schedule.
  - A send claim in DynamoDB makes each reminder go out at most once, even after its schedule has run and deleted itself, or when Scheduler retries.
  - The inbox keeps each Genesys message ID once, because Genesys Cloud re-sends a webhook it didn't see acknowledged in time.
- **One sender interface, three channels.** Open messaging, voice and SMS are three small classes in `src/reminders/senders.py`. Adding WhatsApp is one more (see "Adapt it").

**Where Genesys meets AWS:** [`src/reminders/senders.py`](src/reminders/senders.py#L3-L6), the senders that hand each due reminder to Genesys Cloud's agentless messaging, voice or SMS.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

**Step 7, event-driven follow-up (reminders).** After a nurse wraps up a CareConnect conversation, module 02 creates the care-plan tasks and publishes `FollowUpPlanned`. This module sends the reminders the scenario lists for that wrap-up code, for example "your refill request has been sent to your pharmacy" two days later. It reads module 01's participant data (`careconnect.patient_ref`) and uses module 08's follow-up grants.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph A["Your AWS account"]
    CB["Module 02 bus<br/>FollowUpPlanned"] -->|"1"| R["Rule"]
    R -->|"2"| P["Lambda planner"]
    P -->|"3. patient_ref"| EHR["Module 08<br/>follow-up grant function"]
    P -->|"4. one per reminder"| SCH["EventBridge Scheduler<br/>one-time schedules, IDs only"]
    P --> T[("DynamoDB<br/>grant IDs, send claims, inbox<br/>KMS key")]
    SCH -->|"5. when due"| S["Lambda sender"]
    S -->|"6. grant"| EHR
    S --> T
    WH["API Gateway<br/>POST /webhook, GET /inbox"] --> IN["Lambda inbox"]
    IN --> T
    R -.->|"failures"| Q[("SQS DLQ")]
    SCH -.->|"failures"| Q
  end
  subgraph G["Genesys Cloud org"]
    S -->|"7. agentless message"| OM["Open messaging integration"]
    S -.->|"7. contact (voice)"| CMP["Agentless campaign<br/>+ outbound call flow"]
    S -.->|"7. agentless SMS"| SMS["SMS number"]
    API["Platform API<br/>participant data"]
  end
  P -->|"3"| API
  OM -->|"8. signed webhook"| WH
  CMP -.->|"8. call or voicemail"| PH["Patient phone<br/>(demo: your phone)"]
  SMS -.-> PH
  U["Presenter"] -->|"9. inbox key"| WH
```

1. Module 02 publishes `FollowUpPlanned` (IDs, template IDs and send times) on its follow-up bus.
2. This module's rule sends it to the planner, which validates it against module 02's contract (a vendored copy).
3. The planner reads `careconnect.patient_ref` from the conversation's participant data (and nothing else) and asks module 08's follow-up function for a grant, invoking it directly with Lambda. It keeps only the grant ID.
4. It creates one one-time schedule per reminder in the module's schedule group. Each time is moved into the scenario's contact hours, or replaced by the demo delay. The payload holds IDs only and is encrypted with the module's KMS key.
5. When a reminder is due, Scheduler invokes the sender.
6. The sender claims the send, then asks module 08 for the first name (and, for voice or SMS, the phone number) through the grant. It fills in the scenario template. `{first_name}` is the only placeholder.
7. **This is where AWS hands off to Genesys Cloud.** The sender calls the Platform API: an agentless open message (default), a contact added to an always-running agentless campaign (voice), or an agentless SMS.
8. Genesys Cloud delivers it. For open messaging, Genesys Cloud POSTs the message to this module's webhook, signed with `X-Hub-Signature-256`. For voice, the outbound flow reads the reminder aloud, or leaves it after the beep on a voicemail.
9. The presenter opens the demo inbox page and enters the inbox key to see the message.

Failures: EventBridge and Lambda retry the planner, and Scheduler retries the sender for up to 15 minutes. Anything that still fails lands in the encrypted dead-letter queue. A send whose outcome is unknown (Genesys accepted it, then the function crashed) is never retried: sending twice is worse than not sending.

Contracts: [`schemas/`](schemas/) for `FollowUpPlanned` (module 02's, copied), the schedule payload (`reminder_due`) and the inbox webhook body (`inbox_message`), with examples.

## Prerequisites

**Genesys Cloud org**
- **Open messaging (default):** nothing beyond an OAuth client that can create open messaging integrations and send agentless messages (Conversation > Message > Create).
- **Voice:** outbound PSTN calling from a telephony site, and Outbound (agentless campaigns). The plan looks the site up by name (`reminders.voice_site`, default "PureCloud Voice - AWS") and fails if the org has no site with that name. The OAuth client also needs Outbound > Campaign, Contact List and Contact permissions. In the CareConnect sandbox org, outbound calls can't be placed yet: see Capability status.
- **SMS:** an SMS number in the org.
- Module 01's participant data on the conversation (`careconnect.patient_ref`), and module 02's wrap-up handling.

**AWS account:** permission to create EventBridge rules, EventBridge Scheduler schedule groups, Lambda functions, API Gateway HTTP APIs, DynamoDB tables, SQS queues, KMS keys, Secrets Manager secrets, IAM roles, CloudWatch log groups and SSM parameters.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2, Python 3.12 (via uv).

**Other modules:** in the same deployment:
- [12-governance](../12-governance/) for the Genesys OAuth secret;
- [08-ehr-data](../08-ehr-data/) for the follow-up grant function;
- [02-event-streaming](../02-event-streaming/) for the follow-up bus, with [01-front-door](../01-front-door/) in front of it.

Or set `genesys_secret_arn`, `genesys_secret_kms_key_arn`, `followup_function_arn` and `followup_bus_name` yourself.

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown. In the CareConnect repo the order is 12 → set the secret → 08 → load → 01 → 02 → 10.

In your parameters file, choose the channel and, for a demo, the demo options:

```yaml
channels:
  reminder: open_messaging      # or voice, sms
reminders:
  demo_delay_minutes: 2         # demo: reminders 2 minutes after wrap-up
  demo_recipient: null          # voice and SMS demos: your own phone (E.164), in a git-ignored file
  caller_id_number: null        # voice: an org phone number
  caller_id_name: "CareConnect Health"   # voice: the caller ID name
  voice_site: "PureCloud Voice - AWS"   # voice: your telephony site's name
  sms_from_number: null         # sms: an org SMS number
```

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 10-proactive-engagement
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/10-proactive-engagement/infra init
terraform -chdir=modules/10-proactive-engagement/infra apply
```

Apply takes about a minute.

**From a copy of this folder:** copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars` and fill in your org, Region, the other modules' outputs, the channel and the templates. Export the `GENESYSCLOUD_*` variables, then run `terraform -chdir=infra init && terraform -chdir=infra apply`.

## Try it

With `demo_delay_minutes: 2` and the open messaging channel:

1. Open the inbox page: `terraform -chdir=infra output -raw inbox_url`. Get its key with `aws secretsmanager get-secret-value --secret-id $(terraform -chdir=infra output -raw inbox_key_secret_name) --query SecretString --output text`.
2. Run module 01's demo: verify as the persona in the web messenger, ask for a refill, and answer the conversation as your demo agent. If module 03 is deployed, ask the assistant for a person after verification (the `patient_asked` handoff goes to Patient Services), or apply module 01 with `-var frontdoor_self_service=false`. Otherwise the AVA completes the refill and ends the chat, so no agent can wrap it up.
3. Wrap up with **Refill requested (<deployment>)**.
4. About two minutes later, enter the key on the inbox page. Expected: "Hi <first name>, this is CareConnect Health. Your refill request has been sent to your pharmacy." It appears once.
5. Check the planner and sender log groups. Expected: `reminder_scheduled` and `reminder` records with schedule names, template IDs and outcomes only. No names, numbers or text.

Automated version: `tests/sandbox/test_step7_reminders.py` (see its docstring). It waits while you wrap up one conversation, checks the inbox, then replays the same `FollowUpPlanned` and checks that no second reminder arrives.

## Try it on its own

**Journey-only.** Module 10 has no sample-input driver. Its try set is the foundation (12 and 08) plus 01, 02 and 10, and you try it with the live path in "Try it" above.

Why it can't be tried alone: a reminder needs a follow-up grant from module 08, and the planner gets one by exchanging the conversation's `careconnect.patient_ref` while the patient's 60-minute verification session is still live. That reference and session exist only on a conversation where the patient verified in module 01's front door. No event carries a `patient_ref`: module 02's `FollowUpPlanned` holds IDs and template IDs only, and the planner reads the reference from the conversation itself. A driver would have to fake a verification, which would bypass the hand-off this module exists to show.

Deploy the try set (it skips modules already deployed and asks before each apply):

```bash
uv run scripts/try.py 10-proactive-engagement --params params/<deployment>.yaml
```

Then follow "Try it" with `reminders.demo_delay_minutes: 2`: verify in module 01's web messenger, answer and wrap up the conversation with a code that has reminders, and read the reminder on the inbox page about two minutes later.

**Billable while deployed:** the KMS keys and secrets of modules 12, 08, 01, 02 and 10 (see Cost here and in each of those modules). A reminder is a few requests, fractions of a cent.

**Participant data it reads:** `careconnect.patient_ref` (module 01).

## Adapt it to your use case

- **Change the reminders:** in the CareConnect repo, edit `journey/<pack>/steps/7-follow-up.yaml`. Each wrap-up code key lists `reminders` (template and `send_after_hours`). Each template is plain text with `{first_name}`, and the file also sets `contact_hours`. Keep templates free of clinical details.
- **Switch channels:** set `channels.reminder` and the matching `reminders.*` values, then apply again. Only one channel is active per deployment.
- **Add WhatsApp:** add a `WhatsAppSender` to `src/reminders/senders.py` that calls the same agentless API with `toAddressMessengerType: whatsapp` and an approved message template (WhatsApp requires one for business-initiated messages). Add a `genesyscloud_conversations_messaging_integrations_whatsapp` resource, then allow `whatsapp` in the channel variable and the parameters schema. Not built in v1.
- **Use a real patient app:** replace the demo inbox with your own open messaging middleware. Point `outbound_notification_webhook_url` at it, and verify the signature the same way (`src/reminders/inbox.py`, `signature_ok`).
- **Inspect and redrive failures:** `aws sqs receive-message --queue-url $(terraform -chdir=infra output -raw dlq_url)` shows failed events and schedules (IDs only). Fix the cause, then invoke the planner or sender with the message body. A reminder whose send claim says `sending` was possibly delivered: check before resending.

## Teardown

```bash
terraform -chdir=infra destroy
```

This removes the schedule group, which deletes any reminders that haven't gone out yet. It also removes the rule, the functions, the API, the table, the queue, the secrets, the SSM parameters, and the Genesys Cloud open messaging integration or the voice campaign and its flow, contact list and wrap-up code. For voice, contacts still in the list are deleted with it. The KMS key is scheduled for deletion after 7 days. Tear down module 10 before 02 and 08. Then confirm:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module 10-proactive-engagement
```

## Cost

Idle cost is about **$1.80 per month**: the KMS key ($1) and two Secrets Manager secrets ($0.40 each, open messaging only). Schedules, Lambda, DynamoDB on demand, SQS, API Gateway and SSM standard parameters charge per request: fractions of a cent per demo. An always-running agentless campaign with an empty list costs nothing. Each voice reminder uses Genesys Cloud Voice outbound minutes, and each SMS is billed by your SMS provider.

## Capability status

Everything here is generally available: EventBridge Scheduler, open messaging, agentless messaging, agentless outbound campaigns, CX as Code and the AWS services. No adapters.

| Channel | Status |
|---|---|
| Open messaging (default) | Built and tested end to end in the sandbox |
| Voice | Built and unit-tested. The flow syntax and campaign behavior were verified in the sandbox (29 Oct 2026). A live call couldn't be placed there: outbound PSTN calling isn't set up in the sandbox org |
| SMS | Built and unit-tested. Not sandbox-tested (no SMS number in the sandbox org) |

Web messaging isn't a reminder channel. Genesys Cloud's agentless messaging covers SMS, WhatsApp and open messaging, and a web messaging visitor can't be reached after their session ends.

**Demo-only shortcuts:**
- **The demo inbox stands in for a patient's messaging app.** Its page is protected by one shared key. In production, deliver to your own app or a consumer channel.
- **`demo_recipient` and `demo_delay_minutes`** are demo controls. Without them, reminders go to the synthetic patient's fictional number at the scenario's times.
- **OAuth client:** the functions use the same OAuth client that deploys the module. In production, give them a dedicated client with only the permissions listed under Prerequisites.
- **Consent and compliance:** reminder content, consent and contact-time rules (for example TCPA for calls and texts in the US) are your responsibility. CareConnect makes no compliance claim.

## Optional connectors

None.

## Related Genesys blueprints

- [Send an SMS via API](https://developer.genesys.cloud/blog/2024-09-27-agentless-sms-api/) (agentless messaging).
- [Open messaging](https://developer.genesys.cloud/commdigital/digital/openmessaging/) and [validate webhook notifications](https://developer.genesys.cloud/api/digital/openmessaging/validate).
- [Create an agentless campaign](https://help.mypurecloud.com/?p=13914) and [outbound call flows](https://help.mypurecloud.com/articles/outbound-call-flows/).
- [EventBridge Scheduler](https://docs.aws.amazon.com/scheduler/latest/UserGuide/what-is-scheduler.html) (AWS documentation).

## Voice reminders and contact cleanup

For voice, the reminder text (including the first name) sits in the Genesys Cloud contact list until the call has a final result. Thirty minutes after adding the contact, the sender checks the contact, and deletes it once the dialer has recorded a final result. If the call is still in progress, it checks again every 30 minutes, up to 12 times. A contact left after that can be deleted in **Outbound > Contact Lists**.
