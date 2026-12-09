# Requirements: 10-proactive-engagement (Slice 3)

> Status: approved 29 October 2026 ("yes for all"). Decisions are recorded at the end; the requirements below are written against them.

## Introduction

Module 10 is the second half of journey step 7, event-driven follow-up (`BUSINESS_INTENT.md` Section 5.2). Module 02 already plans the follow-up when a nurse wraps up a conversation: it creates the care-plan tasks and publishes a `FollowUpPlanned` event with the reminders to send (template IDs and send times, no patient data). Module 10 schedules each reminder and, when it's due, sends it to the patient through Genesys Cloud on the channel set in the parameters file.

The pattern it teaches: *"Schedule work in AWS with EventBridge Scheduler, and let Genesys Cloud deliver it to the customer: AWS decides when, Genesys owns the channel."*

It depends on module 02's deployed outputs (the CareConnect follow-up bus) and module 08 (patient first name and contact details), and on module 12 (Genesys OAuth secret, KMS key).

### What Genesys Cloud can deliver without an agent (checked 29 October 2026)

| Channel | Agentless send | In the sandbox org |
|---|---|---|
| Web messaging | **Not supported.** The agentless messaging API covers SMS, WhatsApp and open messaging. A web messaging guest can't be reached after their session ends | 1 deployment (module 01) |
| SMS | Agentless SMS API (`POST /api/v2/conversations/messages/agentless`) | **No SMS number** |
| Voice | Agentless outbound campaign: the dialer calls the number and an outbound call flow reads the reminder with text-to-speech | Dialer available, 1 phone number (+1 555-555-0100, shared with Existing Route), recording on |
| Open messaging | Agentless API with an open messaging integration; Genesys POSTs each message to a webhook you host | None yet; no number needed |
| WhatsApp | Agentless API with approved templates | Out of scope for v1 |

So the `channels.reminder` default in the parameters file (`web_messaging`) can't work as written. See open question 1.

## Glossary

- **FollowUpPlanned:** the event module 02 publishes on its bus (`source: careconnect.followup`). Fields: `conversation_id`, `participant_id`, `wrapup_key`, `planned_at`, `task_workitem_ids`, and `reminders[]` with `template_id` and `send_at`. Delivered at least once.
- **EventBridge Scheduler schedule:** a one-time schedule that invokes a target at a given time. Its name is unique per group, which gives a natural duplicate check.
- **Agentless campaign:** a Genesys Cloud outbound campaign with no agents. The dialer places the call and sends answered calls to an outbound call flow.
- **Reminder template:** text in the scenario pack (`steps/7-follow-up.yaml#templates`) with placeholders such as `{first_name}`. Templates never contain clinical details.

## Requirements

### Requirement 1: Receive planned reminders

**User story:** As a builder, I want module 10 to react to module 02's event without changes to module 02, so that the modules stay independent.

1. THE module SHALL subscribe to `FollowUpPlanned` on module 02's follow-up bus with an EventBridge rule, reading the bus name from module 02's deployed outputs (or a variable).
2. THE module SHALL validate each event against module 02's `followup_planned` schema (vendored copy) and SHALL reject invalid events to a dead-letter queue without scheduling anything.
3. WHEN the same `FollowUpPlanned` is delivered more than once, THE module SHALL schedule each reminder once (eval: step 7 duplicate delivery).

### Requirement 2: Schedule reminders

**User story:** As a nurse, I want reminders sent at the time the care plan says, so that patients hear from us when it matters.

1. FOR each reminder, THE module SHALL create a one-time EventBridge Scheduler schedule at `send_at`, named deterministically from `conversation_id`, `participant_id` and `template_id`, in a schedule group owned by the module.
2. IF a schedule with that name already exists, THE module SHALL treat the reminder as already scheduled.
3. THE schedule SHALL carry only IDs (conversation, participant, template, and the patient reference from open question 3), never names, contact details or message text.
4. Schedules SHALL delete themselves after they run (`ActionAfterCompletion: DELETE`).
5. WHERE the demo delay is set (open question 4), THE module SHALL schedule each reminder that many minutes after `planned_at` instead of at `send_at`, and SHALL log that the demo delay was applied.

### Requirement 3: Send a due reminder

**User story:** As a patient, I want a short, friendly reminder on the channel I use, so that I know what happens next.

1. WHEN a schedule fires, THE module SHALL resolve the template text from deployed configuration and fill `{first_name}` from the EHR (module 08), passing module 08 only what it needs.
2. THE module SHALL send the reminder through Genesys Cloud on the configured channel (open question 1). Message text SHALL be built only at send time and SHALL NOT be stored or logged.
3. IF sending fails with a retryable error (throttling, 5xx), THE module SHALL retry with backoff, then dead-letter the reminder. It SHALL NOT send the same reminder twice when a retry follows a send that actually succeeded (idempotency record per schedule name).
4. IF the patient can't be resolved, or has no contact address for the channel, THE module SHALL skip the reminder with a reason code and SHALL NOT fail the batch.
5. THE module SHALL log the schedule name, channel, outcome and reason code only, never names, addresses, phone numbers or message text (E14).

### Requirement 4: Channels

1. THE parameters file SHALL select the channel (`channels.reminder`). The module SHALL support the channels decided in open question 1, each behind one small sender interface, so that adding a channel (for example WhatsApp) is one new sender plus configuration.
2. Each channel's Genesys Cloud objects (campaign and outbound flow, or open messaging integration, or SMS number) SHALL be created by the module's Terraform when that channel is selected, and removed at teardown.
3. THE README SHALL document how to add WhatsApp as a channel (`BUSINESS_INTENT.md` Step 7), without building it.

### Requirement 5: Safety, cost and teardown

1. Reminders SHALL go only to synthetic patients' contact details or to the demo recipient (open question 2). THE module SHALL never be pointed at real patient contact data, and the README SHALL say so.
2. All stored data (idempotency records, dead-letter queue) SHALL be encrypted with module 12's key or the module's own customer-managed key.
3. Idle cost SHALL be near zero: EventBridge Scheduler, Lambda and DynamoDB on demand; no always-on compute.
4. Teardown SHALL remove the schedule group (and any pending schedules), the Genesys Cloud channel objects, and every AWS resource (E15).
5. THE README SHALL state that reminder content, consent and contact-time rules (for example TCPA for calls and texts in the US) are the adopter's responsibility, and that CareConnect makes no compliance claim.

### Requirement 6: Evals

1. E2, E6, E13, E14, E15 (module gate).
2. E5 step 7: a wrap-up with a reminder produces exactly one delivered reminder on the configured channel, including when `FollowUpPlanned` is delivered twice; and a send failure followed by a retry delivers once.
3. E12: the reminder reaches the demo recipient within 2 minutes of its (demo-delayed) send time (proposed).

## Decisions (29 October 2026)

1. Channels: **voice** (default, agentless outbound campaign) and **open messaging** (webhook into a module-hosted demo inbox) are built; **SMS** is an optional third sender for orgs with an SMS number. `web_messaging` is replaced by `open_messaging` in the parameters schema, and `BUSINESS_INTENT.md` Step 7 and Section 8.3 are updated.
   - **Revised 29 Oct 2026, after the voice spike:** **open messaging is the default**. The sandbox org can't place outbound PSTN calls: the Genesys Cloud Voice site's route is managed and can't be edited, and the Meridian Demo site's route can't be enabled until its location has an emergency number that supports ELIN. Voice is built and unit-tested, and documented as needing outbound PSTN calling. Its sandbox test waits until an org can dial out.
2. Demo recipient: `reminders.demo_recipient` (demo-only, git-ignored parameters file) replaces the patient's address for every reminder when set.
3. Patient identity: module 08 adds a follow-up grant (7 days, first name and contact address only). Module 10 stores only the grant ID.
4. Demo timing: `reminders.demo_delay_minutes` overrides `send_after_hours` when set.
5. Contact hours: a scenario setting holds reminders outside the window; ignored when the demo delay is set.

## Open questions (as asked)

1. **Default channel.** Web messaging can't receive agentless reminders, and the org has no SMS number. Options:
   - **a. Voice (recommended default):** an agentless campaign calls the recipient and reads the reminder. It uses the org's phone number and the recording you just turned on, and it's the most realistic demo: the presenter's phone rings.
   - **b. Open messaging:** Genesys delivers the message to a webhook in your AWS account, shown on a small "patient inbox" page the module hosts. No phone number needed and nothing reaches a real phone, but it's a stand-in for a consumer channel.
   - **c. SMS:** optional, for orgs with an SMS number.
   Proposal: build voice (default) and open messaging; SMS as a documented third sender only if you want it in v1. Replace `web_messaging` in the parameters enum with `open_messaging` and update `BUSINESS_INTENT.md` (Step 7, Section 8.3).
2. **Who gets the reminder.** The synthetic patients' phone numbers are fictional, so a real demo has to call or text the presenter. Proposal: a parameter `reminders.demo_recipient` (the presenter's own number, kept in the git-ignored parameters file) that replaces the patient's address for every reminder, labeled demo-only. Without it, the module uses the synthetic patient's address from the EHR.
3. **How module 10 knows the patient.** `FollowUpPlanned` carries no patient identity, and module 08's `patient_ref` expires 60 minutes after verification, while reminders go out 24–72 hours later. Options:
   - **a. (recommended)** Module 08 adds a narrow follow-up grant: when module 10 receives `FollowUpPlanned` (minutes after wrap-up), it reads the conversation's `careconnect.patient_ref` participant data from Genesys and exchanges it for a grant ID that is valid for 7 days and can only fetch first name and contact address. Module 10 stores only the grant ID. Needs a small module 08 change (two operations).
   - **b.** Module 10 fetches first name and address at plan time and stores them, encrypted, until the reminder is sent. Simpler, but module 10 then stores patient data.
   - **c.** Module 02 adds the patient reference to `FollowUpPlanned` (still needs a or b, because the session expires).
4. **Demo timing.** `send_after_hours` is 24–72 hours. Proposal: a parameter `reminders.demo_delay_minutes` (for example 2) that sends every reminder that many minutes after wrap-up instead, so a demo shows the whole loop.
5. **Contact-hours window.** Should the module hold reminders outside a window (for example 09:00–20:00 in the scenario's time zone)? Proposal: yes, a scenario setting, ignored when the demo delay is set.
