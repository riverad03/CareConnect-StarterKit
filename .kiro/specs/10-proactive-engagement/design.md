# Design: 10-proactive-engagement (Slice 3)

> Status: approved 29 October 2026, with the review decisions below.

## Overview

```
module 02 bus ── FollowUpPlanned ──▶ rule ──▶ planner λ ──▶ EventBridge Scheduler (one-time schedules)
                                               │  ▲                      │ at send time
                                               │  └ module 08: create_followup_grant
                                               ▼                         ▼
                                         DynamoDB (grant IDs,       sender λ ── module 08: get_followup_contact
                                         send claims; CMK)              │
                                                                        ├─ voice: add contact → agentless campaign → outbound flow (TTS)
                                                                        ├─ open messaging: agentless message → webhook λ → demo inbox
                                                                        └─ sms (optional): agentless SMS
```

Two Lambda functions do the work, a third receives open messaging webhooks:

| Function | Trigger | Does | Never |
|---|---|---|---|
| `planner` | EventBridge rule on module 02's bus | Validates `FollowUpPlanned`, gets a follow-up grant, creates one schedule per reminder | Stores names, addresses or text |
| `sender` | EventBridge Scheduler | Claims the send, resolves contact through the grant, fills the template, sends through Genesys | Logs text or addresses |
| `inbox` | API Gateway (open messaging only) | Verifies the webhook signature, keeps the message for the demo inbox page for 24 hours | Accepts unsigned requests |

## Key decisions

### 1. Patient identity: module 08 follow-up grant

`FollowUpPlanned` has no patient identity, and `patient_ref` expires 60 minutes after verification. The planner runs within seconds of wrap-up, while the session is still live.

1. The planner reads the conversation from Genesys (`GET /api/v2/conversations/{id}`) and takes `careconnect.patient_ref` from the customer participant's attributes (module 01 sets it).
2. It calls module 08's new read operation `create_followup_grant({patient_ref})`. Module 08 checks the session and writes `GRANT#<grant_id>` → `patient_id` with a 7-day expiry, then returns the opaque `grant_id`.
3. At send time the sender calls `get_followup_contact({grant_id, channel})`. Module 08 returns `first_name` and one `address` for the channel (phone for voice and SMS; nothing for open messaging, which uses the demo inbox), or `not_found`.

Module 10 stores only grant IDs. Module 08 exposes no other data through a grant, and grants can't be used with any other operation. If the session has already expired at plan time (wrap-up more than 60 minutes after verification), the planner skips the reminders with reason `session_expired`.

Module 10 calls module 08's read function directly with `lambda:InvokeFunction` (a declared dependency on 08's `read_function_name` output), not through Genesys. The read function's IAM gets one more condition: `PutItem` on `GRANT#*` as well as `SESSION#*`.

### 2. Scheduling and idempotency

- **Schedule name:** `cc-<deployment>-<sha256(conversation_id:participant_id:template_id)[:24]>`, in schedule group `careconnect-<deployment>-10`. `CreateSchedule` with an existing name raises `ConflictException`, which the planner treats as "already scheduled". This only covers *pending* schedules. The sandbox showed that a duplicate arriving after the schedule has run (and deleted itself) creates it again. The send claim below then stops the second send (verified: sender outcome `duplicate`).
- **Inbox:** Genesys Cloud re-sent one webhook 6 s after the first, which took longer because of a cold start. The inbox now keeps each message ID once (`INBOX#MSG#<id>`).
- **Scheduler execution role trust:** `aws:SourceArn` is the schedule *group* ARN. A condition on schedule ARNs makes `CreateSchedule` fail with "The execution role you provide must allow AWS EventBridge Scheduler to assume the role" (found in the sandbox).
- **Time:** `send_at` from the event, moved forward into the contact-hours window (scenario setting `contact_hours: {timezone, start, end}` in `steps/7-follow-up.yaml`). With `reminders.demo_delay_minutes` set, it's `planned_at + delay` and the window is skipped.
- **Payload:** `{schedule_name, grant_id, template_id, conversation_id}`. IDs only.
- **Cleanup:** `ActionAfterCompletion: DELETE`. Scheduler retries up to 3 times over 15 minutes, then sends to a dead-letter queue.
- **Send at most once:** the sender writes `SEND#<schedule_name>` with a condition (`attribute_not_exists`) and status `sending`, sends, then sets `sent`. A retry that finds `sent` stops. A retry that finds `sending` older than 5 minutes stops with reason `outcome_unknown` and goes to the dead-letter queue. Sending twice is worse than not sending, and the dead-letter queue makes it visible.

### 3. Channels

One small interface: `send(recipient, text, reminder_id) -> outcome`. The parameters file selects the sender.

**Default channel:** open messaging (revised after the voice spike; see requirements decision 1).

**Voice: agentless outbound campaign (needs outbound PSTN calling in the org)**
- Terraform creates:
  - a contact list (columns `reminder_id`, `phone`, `message`);
  - a call analysis response set: live voice goes to the outbound flow; answering machine goes to the same flow, which leaves the message;
  - an outbound call flow that reads `message` with text-to-speech and hangs up;
  - a wrap-up code "Reminder delivered (<deployment>)";
  - an agentless campaign with `always_running = true`, one outbound line, and caller ID from `reminders.caller_id_number` / `caller_id_name`, on the site named by `reminders.voice_site`.
- The sender adds one contact (`POST /api/v2/outbound/contactlists/{id}/contacts`, with the contact ID set to the schedule name). The running campaign dials it.
- The sender then deletes the contact after the campaign records a final call result, or the next sender run does. The message, with the patient's first name in it, is held in the Genesys contact list only until then.
- **Spike result (29 Oct 2026):**
  - **Settings key:** the outbound flow's settings key is `settingsOutboundCall: {contactList, wrapupCode}`.
  - **Contact columns:** the flow reads them as `Call.Contact.<column>`. Archy validates column names against the contact list. `Outbound.*` and `Call.ContactListId` are not valid.
  - **Campaign:** an always-running agentless campaign accepted a contact added through the API, keeping the client-set contact ID, and attempted it after about 2 minutes.
  - **No call placed:** the attempt ended `ININ-OUTBOUND-STUCK-INTERACTION`, and no conversation was created. A manual agent call to the same mobile number is refused with "number cannot be dialed". The sandbox org has no outbound PSTN calling: the site's default outbound route has no external trunks.
  - **Still to test:** voice delivery needs an org with outbound PSTN calling enabled.

**Open messaging: demo inbox**
- Terraform creates:
  - an open messaging integration, whose webhook is the module's `inbox` API route;
  - a webhook signature secret in Secrets Manager;
  - DynamoDB items with a 24-hour TTL;
  - a small HTML page at `GET /inbox`, protected by a key from Secrets Manager.
- The sender calls `POST /api/v2/conversations/messages/agentless` with `toAddressMessengerType: open`, from the integration, to the fixed address `careconnect-demo-inbox`.
- Genesys POSTs the message to the webhook. The `inbox` function verifies `X-Hub-Signature-256` (HMAC-SHA256 over the raw body) and keeps it for the page.
- This channel is labeled a stand-in for a consumer messaging app.
- **Spike result (29 Oct 2026):**
  - The agentless send returned 202, and the webhook was called 5.3 s later.
  - `X-Hub-Signature-256` is `sha256=` followed by the **base64**, not hex, HMAC-SHA256 of the raw body, keyed with the integration's signature token.
  - The body is the Open NormalizedMessage: `type: Text`, `direction: Outbound`, `text`, `conversationId`, `channel.{to,from,messageId,time}`.
  - Headers include `genesys-organization-id`, which the inbox also checks against the org ID.
  - The account returns 403 for public Lambda function URLs, so the webhook must sit behind API Gateway, as designed.

**SMS (optional):** the same agentless API with `toAddressMessengerType: sms`, from an SMS number given in `reminders.sms_from_number`. It's built as a sender with unit tests. It's only tested in the sandbox when an org has an SMS number (this one doesn't).

**Recipient:** `reminders.demo_recipient` if set, otherwise the address from module 08. With the CareConnect pack, the fallback is a fictional 555 number, so the README says a real demo needs `demo_recipient`.

### 4. Configuration

Parameters (`params/schema.json`), all optional, with defaults:

```yaml
channels:
  reminder: voice            # voice | open_messaging | sms   (web_messaging removed)
reminders:
  demo_recipient: null       # presenter's own E.164 number; demo-only, git-ignored file
  demo_delay_minutes: null   # e.g. 2; overrides send_after_hours and contact hours
  caller_id_number: null     # voice: an org DID (E.164); required for voice
  caller_id_name: CareConnect Health
  voice_site: PureCloud Voice - AWS
  sms_from_number: null      # sms only
```

`params.py validate` rules:
- voice needs `caller_id_number`;
- sms needs `sms_from_number`;
- `demo_recipient` must be E.164.

Scenario inputs: `steps/7-follow-up.yaml#templates`, `#contact_hours` (new), and `#wrap_up_codes` (for template IDs).

### 5. Security

- **Per-function IAM roles:**
  - planner: invoke module 08's read function, create schedules in its group, `iam:PassRole` for the scheduler role only, and read/write its table;
  - sender: invoke module 08's read function, read its table, read the Genesys secret, `scheduler:DeleteSchedule` in its group;
  - inbox: put/get its table items and read its two secrets.
- **Customer-managed KMS key (the module's own):** the table, the dead-letter queues, the logs and the scheduler payloads (Scheduler supports a customer-managed key).
- **Genesys OAuth:** module 12's secret, read at runtime. The OAuth client needs outbound contact-list write and agentless message permissions. The README lists them.
- **Logs:** schedule name, channel, outcome and reason code. The template ID is fine to log; template text, `first_name`, addresses and contact IDs are not.
- **Webhook:** signature verified before parsing. Bodies that fail verification get `401` with no detail.

### 6. Module 08 changes (small, versioned)

- New schemas: `create_followup_grant.{input,output}`, `get_followup_contact.{input,output}`.
- New operations in `operations.py`, both in `READ_OPERATIONS`, which is invoked only by AWS principals. Genesys data actions aren't created for them: Terraform skips them with a `genesys_exposed: false` list.
- `DynamoDbBackend.put_grant/get_grant`, also used by the FHIR backend through `control`.
- Tests: a grant needs a live session; an expired grant returns `not_found`; a grant can't be used as a `patient_ref`; the voice channel returns phone, open messaging returns no address.
- New output `followup_grant_ttl_days`; manifest update.

### 7. Module 02

No change. Module 10 vendors a copy of `followup_planned.schema.json` and checks it in CI against module 02's copy. E6 contract drift would fail the check.

## Cost

- **Idle:** about $1.40/month (KMS key $1, secrets $0.40 each, and one or two of them, depending on channel).
- **Free when idle:** an always-running agentless campaign with an empty list.
- **Per reminder:** one outbound voice minute at Genesys Cloud Voice rates (voice), or nothing (open messaging). Scheduler and Lambda use is negligible at demo scale.

## Teardown

`terraform destroy` removes, in dependency order:
- the campaign (stopped first), contact list, flow, response set and wrap-up code;
- the open messaging integration;
- the schedule group with any pending schedules;
- the API, functions, table, queues, secrets and key.

`teardown_scan` adds a check for leftover schedules and campaigns.

## Testing

- **Unit:**
  - planner: validation, schedule name, contact hours, demo delay, duplicate delivery, expired session;
  - sender: claim states, each channel with an HTTP double, skip reasons, no text in logs;
  - inbox: signature valid, invalid and missing;
  - module 08: the grant tests.
- **Sandbox, per channel:**
  - deploy 12, 08, 01, 02 and 10 with `demo_delay_minutes: 2`;
  - a verified web messaging conversation, then wrap-up `refill_requested`, then one reminder delivered (voice: the presenter's phone rings; open messaging: the message appears in the inbox);
  - deliver `FollowUpPlanned` again by hand: no second reminder;
  - E14 log scan, then teardown and E15.

## BUSINESS_INTENT updates (with this module)

- Step 7: channels are voice, open messaging or SMS. Web messaging can't receive agentless messages.
- Section 8.3:
  - voice reminders need an org phone number, Outbound (agentless campaigns) and trunk recording settings unchanged;
  - SMS stays optional;
  - open messaging needs nothing extra.
- Module catalog row 10: "Outbound (agentless voice campaigns), agentless messaging (open messaging, SMS)".

## Decisions on review (29 October 2026)

1. Voice text goes in the contact list; the sender deletes the contact after the call's final result.
2. Answering machines get the reminder as a voicemail.

## Open points as raised

1. **Voice message in the Genesys contact list:** the patient's first name sits in the contact list until the call completes and the contact is deleted. The alternative is for the outbound flow to fetch the text with a data action, so the contact list holds only the reminder ID. That's more moving parts, and the text would cross Genesys anyway. Recommendation: the contact-list approach, deleting the contact after the call result.
2. **Answering machines:** leave the message on voicemail (recommended for a demo) or hang up.
