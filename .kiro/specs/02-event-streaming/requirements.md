# Requirements: 02-event-streaming (Slice 1)

## Introduction

Module 02 is the first half of journey step 7, event-driven follow-up (`BUSINESS_INTENT.md` Section 5.2). When an agent wraps up a CareConnect conversation, Genesys Cloud publishes the wrap-up event to Amazon EventBridge. AWS reacts by creating the care-plan tasks the scenario pack defines for that wrap-up code, exactly once, even when the event arrives twice.

The pattern it teaches: *"Let Genesys Cloud push events to your AWS account. Filter and trim them in EventBridge, then react in a Lambda function that is safe to run twice."*

It builds on module 12 (Genesys OAuth secret, data protection) and reads module 01's deployed outputs (queue and wrap-up code IDs). Reminders (the second half of step 7) are module 10, Slice 3. Module 02 hands them off as an event, so module 10 can consume it later without changes to 02.

Slice 1 scope (GA path only):

- **Delivery:** the Genesys Cloud Amazon EventBridge integration, subscribed only to the after-call-work topic, into a partner event bus in the AWS account.
- **Filtering and trimming:** an EventBridge rule that matches only the CareConnect wrap-up codes and passes the Lambda only the fields it needs.
- **Care-plan tasks:** created from `steps/7-follow-up.yaml`, with due times.
- **Exactly-once effect:** an idempotency record per wrap-up, plus a dead-letter queue for events that keep failing.
- **Reminder hand-off:** a CareConnect event with the reminders to schedule, published for module 10.

Out of scope for Slice 1: sending reminders (module 10), outbound messaging, analytics on the event stream (module 11), and any topic other than after-call work.

## Glossary

- **Wrap-up (after-call work, ACW):** the agent picks a wrap-up code that records the outcome of the conversation. Genesys Cloud publishes a `v2.detail.events.conversation.{id}.acw` event when the agent submits it.
- **Partner event source / partner event bus:** the Genesys integration creates a partner event source in the AWS account. Associating it with an event bus of the same name starts delivery.
- **Input transformer:** an EventBridge rule setting that reshapes the event before it reaches the target, so the target never sees the fields that were left out.
- **Care-plan task:** a follow-up action for the care team, such as "Nurse callback to check on symptoms", with a due time.

## Requirements

### Requirement 1: Event delivery from Genesys Cloud

**User story:** As a builder, I want Genesys Cloud events in my AWS account without polling or managing notification subscriptions, so that the integration is serverless end to end.

#### Acceptance criteria

1. THE module SHALL create a Genesys Cloud Amazon EventBridge integration for the configured AWS account and Region, and the matching partner event bus in AWS.
2. THE integration SHALL subscribe only to `v2.detail.events.conversation.{id}.acw`. Additional topics SHALL be a variable, documented in "Adapt it to your use case".
3. WHEN an agent submits wrap-up on a conversation, THE event SHALL reach the module's Lambda function through an EventBridge rule.
4. THE rule SHALL match only events whose wrap-up code is one of the CareConnect wrap-up codes. Other wrap-ups in the org SHALL NOT invoke the function.
5. THE rule SHALL use an input transformer that passes only the event ID, `conversationId`, `participantId`, `wrapupCode` and `eventTime`. Wrap-up notes, addresses, phone numbers, queue and user SHALL NOT reach the function. (Changed during build from seven fields: the function never used queue, user or media type, and EventBridge omits missing variables rather than sending null.)

### Requirement 2: Care-plan tasks from the scenario pack

**User story:** As a solution consultant, I want the right follow-up work to appear as soon as the agent wraps up, so that the demo shows the conversation driving what happens next.

#### Acceptance criteria

1. WHEN a CareConnect wrap-up event arrives, THE function SHALL create one care-plan task for each task the scenario pack lists for that wrap-up code (`steps/7-follow-up.yaml#wrap_up_codes`).
2. EACH task SHALL carry its scenario task ID, title, a due time (wrap-up time plus `due_in_hours`), the conversation ID, the intent and the verification flag from the conversation's participant data, and `journey_step` 7.
3. WHEN the wrap-up code lists no tasks, THE function SHALL record the event as processed and create nothing.
4. IF the wrap-up code is not in the scenario pack, THEN THE function SHALL follow `unknown_wrap_up_code` (`ignore` in v1) and log the outcome without the code's name.
5. Tasks, titles and due offsets SHALL come from the scenario pack through Terraform variables. Changing them SHALL need no change to module code, only a redeploy (E3).

### Requirement 3: Conversation context

**User story:** As a nurse, I want each task to point back to the conversation it came from, so that I can see why it exists without asking the patient again.

#### Acceptance criteria

1. THE function SHALL read the conversation's `careconnect.*` participant data (module 01's contract: `intent`, `verified`, `patient_ref`, `journey_step`) through the Genesys Cloud Platform API, using the OAuth client secret from module 12.
2. THE function SHALL read no other participant data and SHALL NOT read the transcript.
3. IF the conversation has no CareConnect participant data, THEN THE function SHALL still create the tasks, with intent `unknown` and `verified` false.
4. IF the Platform API call fails, THEN THE function SHALL fail the invocation so EventBridge retries it (Requirement 4).

### Requirement 4: Process each event once

**User story:** As a reviewer, I want duplicate deliveries to have no effect, so that patients never get two callbacks for one conversation.

#### Acceptance criteria

1. THE function SHALL record each wrap-up (conversation ID and participant ID) in an idempotency table before it creates tasks, using a conditional write.
2. WHEN the same wrap-up event is delivered more than once, THE function SHALL create its tasks only once (step 7 requirement 3).
3. IF processing fails after the idempotency record is written, THEN a retry SHALL finish the remaining work without duplicating tasks already created.
4. THE rule target SHALL retry failed invocations and send events that still fail to an encrypted dead-letter queue. The README SHALL explain how to inspect and redrive it.
5. Idempotency records SHALL expire after a configurable period (default 7 days).

### Requirement 5: Reminder hand-off for module 10

**User story:** As a builder of module 10, I want a clear event that says which reminders to schedule, so that reminders can be added later without changing module 02.

#### Acceptance criteria

1. AFTER the tasks are created, THE function SHALL publish one `FollowUpPlanned` event to the module's CareConnect event bus, with the conversation ID, the reminders from the scenario pack (template ID and send time) and the task IDs.
2. THE event SHALL contain no message text, names or contact details. Module 10 resolves those at send time.
3. THE event SHALL have a JSON Schema in `schemas/` and SHALL validate against it (E6).
4. WHEN the wrap-up code has no reminders, THE function SHALL NOT publish the event.

### Requirement 6: Security and privacy

**User story:** As a reviewer, I want the event pipeline to be least privilege and free of patient data in logs.

#### Acceptance criteria

1. THE function SHALL have its own IAM role, scoped to its tables, its bus, its queue, its log group, the module 12 secret and its KMS key. No wildcard actions.
2. THE idempotency table, the dead-letter queue and the logs SHALL use a customer-managed KMS key.
3. THE function SHALL log only IDs (conversation, participant, task) and outcomes. No participant data values other than intent, and no transcript text (E14).
4. THE module 12 data protection policy SHALL be attached to the module's log group.
5. All resources SHALL carry the CareConnect tags.

### Requirement 7: Configuration and independence

**User story:** As a builder, I want to point module 02 at my own wrap-up codes, so that I can reuse the pattern in a different contact center.

#### Acceptance criteria

1. THE module SHALL map Genesys wrap-up code IDs to scenario wrap-up code keys from module 01's published outputs, overridable by a variable.
2. THE module SHALL read the AWS account, Region, deployment name and Genesys org from the parameters file. No hardcoded IDs (E13).
3. Module code SHALL contain no use-case wording. Task titles come only from configuration.
4. THE module SHALL deploy and pass its tests after being copied out of the repo, with only its declared deployed-output dependencies (E2).

### Requirement 8: Tests and evals

**User story:** As a reviewer, I want step 7 task creation proven against a real wrap-up, so that "works in the demo" is shown, not assumed.

#### Acceptance criteria

1. THE module SHALL include unit tests for: task creation per wrap-up code, due-time calculation, unknown codes, missing participant data, duplicate delivery, partial-failure retry, and the hand-off event.
2. THE module SHALL include a test that checks the deployed rule's event pattern and input transformer against recorded event samples (matching and non-matching codes, trimmed fields).
3. THE module SHALL include opt-in sandbox tests that check each step 7 task-creation outcome (Section 5.2) after a real wrap-up, and that a redelivered event creates no new tasks.
4. THE module SHALL pass the module gate: E2, E6, E13, E14 (no patient data in module 02 logs after the sandbox run), E15 (including the partner event source), its step 7 task-creation tests in E5, and E1 and E19 for its README.

## Decisions (resolved 28 Oct 2026)

1. **Tasks are Genesys Cloud workitems.** Module 02 creates a workbin and a worktype; the function creates one workitem per scenario task. DynamoDB holds the idempotency records. The catalog row for module 02 in `BUSINESS_INTENT.md` is updated.
2. **Module 01 owns the wrap-up codes.** It creates them from the scenario pack, suffixed "(demo)", assigns them to its queues and publishes their IDs to SSM. Module 02 reads them.
3. **Tasks carry the conversation ID, intent and verified flag only.** No `patient_ref`. A durable patient link is decided with module 10 in Slice 3.
4. **Sandbox test with one real wrap-up.** A maintainer answers a test chat as the demo agent and picks a wrap-up code; the test waits, checks the workitems and replays the event. Module 01 is redeployed for the test.
5. **`FollowUpPlanned` is published now** to a custom bus owned by module 02, with no consumer until module 10.

Requirement 2.1 now reads "create one Genesys Cloud workitem per task". Requirement 4.1 also records each task, so a retry can tell which workitems already exist.

## Open questions for review (answered above)

1. **Where do care-plan tasks live?** I propose **Genesys Cloud workitems** (Task Management, which is enabled in `aws-sandbox-acct`). The module creates a workbin and a worktype, and the function creates one workitem per task, linked to the conversation. The tasks then show up where the care team already works, and the pattern is a round trip: Genesys event → AWS logic → Genesys work. DynamoDB is still used for idempotency. The alternative is a task table in DynamoDB, which matches the catalog row exactly but leaves the tasks invisible in Genesys. If you choose workitems, I'll update the catalog row for module 02 in `BUSINESS_INTENT.md`.
2. **Who owns the wrap-up codes?** The CX as Code provider only lets the queue resource assign wrap-up codes, and module 01 owns the queues. I propose that **module 01 creates the wrap-up codes** (names from the scenario pack, suffixed "(demo)" like the queues), assigns them to its queues and publishes their IDs to SSM. Module 02 reads them. The alternative is module 02 attaching codes to 01's queues with Platform API calls from Terraform, which is harder to follow and can drift when 01 is reapplied.
3. **Patient link on the task.** `patient_ref` expires with the 60-minute verification session, so it's useless on a task due tomorrow. I propose tasks carry the **conversation ID, intent and verified flag only**. The care team opens the conversation in Genesys to see who it was. A durable, opaque patient link (a new module 08 operation) is decided with module 10 in Slice 3, when reminders need contact details. OK to defer?
4. **How a real wrap-up happens in the sandbox test.** After-call work needs a human agent; an OAuth client can't wrap up as a user. I propose: automated unit, contract and rule-pattern tests, plus **one real run where you answer a web chat as a Genesys Cloud agent user and pick a wrap-up code**. The sandbox test starts the guest chat, waits for your wrap-up, then checks the tasks and replays the event to prove there are no duplicates. It takes about five minutes of a maintainer's time. This means redeploying module 01 for the test.
5. **Reminder hand-off event.** OK to publish `FollowUpPlanned` to a small custom bus owned by module 02 now, with no consumer until module 10? The alternative is to leave reminders out of 02 entirely and let module 10 read the tasks later.
