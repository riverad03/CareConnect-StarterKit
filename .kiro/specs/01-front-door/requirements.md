# Requirements: 01-front-door (Slice 1)

## Introduction

Module 01 is CareConnect's intelligent front door, journey step 1 (`BUSINESS_INTENT.md` Section 5.2). A patient starts a conversation, says what they need, and proves who they are against EHR data in AWS before any self-service. The conversation then carries their patient reference and intent to wherever it goes next. If verification fails, it reaches a person with the reason attached.

The pattern it teaches: *"Verify first, then route. Use an Architect flow and Genesys Cloud's own intent detection, and call AWS through Lambda data actions only for what AWS owns: the patient record."*

It builds on module 08, which provides the EHR data actions, and module 12, which provides the Genesys OAuth secret.

Slice 1 scope (GA path only):

- **Channel:** web messaging. Voice reuses the same flow logic once the org has a phone number (Open question 2).
- **Intent detection:** in the GA path, an Architect flow detects intent and routes on it. Navigator is the adapter path, built when it ships (Section 6.2). The adapter flag stays `architect_inbound_flow`.
- **Verification** through module 08's `verify_patient` data action, with disambiguation and a retry limit from the scenario pack.
- **Context on the conversation:** patient reference, intent, verification outcome and reason, as participant data.
- **Routing:** to the queue the scenario pack names for each intent. Unverified and ambiguous patients go to a person with the reason attached.
- **A way to try it:** a local test page with the Messenger snippet, and automated step 1 tests that drive a real web messaging session.

Out of scope for Slice 1: self-service actions (step 2, module 03), triage (step 4, module 05), Navigator and Contextual Intelligence (adapter paths), and voice unless a number is available.

## Glossary

- **Inbound message flow:** the Architect flow that receives each new web messaging conversation.
- **Bot flow:** an Architect digital bot flow that asks questions, captures answers ("slots") and detects intent with Genesys Cloud's natural language understanding.
- **Participant data:** key-value attributes attached to the conversation. Agents, other flows and analytics can read them.
- **Reason code:** the scenario pack's reason a conversation went to a person (`not_found`, `multiple_matches`, `attempts_exceeded`, `intent_needs_person`).

## Requirements

### Requirement 1: Intent detection

**User story:** As a solution consultant, I want the front door to understand what the patient wants in their own words, so that the demo shows natural language at the first touch.

#### Acceptance criteria

1. WHEN a patient starts a conversation, THE flow SHALL ask what they need and detect one of the intents defined in the scenario pack (`steps/1-front-door.yaml#intents`).
2. Intents and their sample utterances SHALL come from the scenario pack. Changing them SHALL need no change to module code, only a redeploy (E3).
3. IF no intent is detected after the configured number of tries, THEN THE flow SHALL use the scenario pack's fallback intent.
4. THE detected intent ID SHALL be attached to the conversation.

### Requirement 2: Verification before any self-service

**User story:** As a reviewer, I want every patient verified against the EHR before the system acts on their behalf, so that the demo models safe identity checks.

#### Acceptance criteria

1. WHEN the intent is known, THE flow SHALL ask for the scenario pack's primary verification factors and call module 08's `verify_patient` data action.
2. WHEN the result is `multiple_matches` with `needs_disambiguation`, THE flow SHALL ask for the disambiguation factors and call `verify_patient` again with all factors.
3. WHEN the result is `matched`, THE flow SHALL attach the `patient_ref` and greet the patient by first name, using `get_patient_context`.
4. IF the result is `not_found`, THE flow SHALL let the patient try again, up to `max_attempts` from the scenario pack.
5. IF verification fails after `max_attempts`, still has multiple matches after disambiguation, or the data action fails, THEN THE flow SHALL route to a person with the reason code attached (`attempts_exceeded`, `multiple_matches` or `not_found`).
6. THE flow SHALL NOT repeat the patient's verification answers back to them or put them in participant data.

### Requirement 3: Context on the conversation

**User story:** As a nurse or agent, I want to see why a conversation reached me and who it's about, so that the patient doesn't have to start over.

#### Acceptance criteria

1. THE flow SHALL set these participant data attributes, prefixed `careconnect.`: `intent`, `verified` (true or false), `patient_ref` (when verified), `reason_code` (when routed to a person for a verification reason), and `journey_step` (`1`).
2. Participant data SHALL contain no names, dates of birth, postal codes or other verification answers.
3. THE attribute names SHALL be documented in the README, so later modules (03, 05, 07) can rely on them.

### Requirement 4: Routing

**User story:** As a solution consultant, I want each intent to reach the right team, so that the demo shows routing driven by context.

#### Acceptance criteria

1. THE module SHALL create the queues named in the scenario pack (`organization.yaml#queues`), unless a queue with that name already exists and the builder chooses to reuse it.
2. WHEN the patient is verified, THE flow SHALL route to the queue the scenario pack sets for the detected intent.
3. WHEN verification fails, THE flow SHALL route to the scenario pack's patient services queue with the reason attached.
4. WHERE an agent email is configured, THE module SHALL add that user to the CareConnect queues, so conversations can be answered in the demo.

### Requirement 5: Web messaging

**User story:** As a solution consultant, I want a working chat entry point in minutes, so that I can show the front door without building a website.

#### Acceptance criteria

1. THE module SHALL create a Messenger configuration and a web messaging deployment that start the inbound message flow.
2. THE module SHALL provide a local HTML test page that loads the Messenger for that deployment. It reads the deployment ID and Genesys environment from Terraform outputs, with no hardcoded IDs.
3. THE README SHALL say the test page is for local demos, with no hosting, authentication or customer-facing branding.

### Requirement 6: Adapters and configuration

**User story:** As a builder, I want to switch to Navigator when it ships without rewriting the front door.

#### Acceptance criteria

1. THE module SHALL read the `navigator` adapter flag. In v1 only `architect_inbound_flow` is built, and `params.py` already rejects other values.
2. THE flow SHALL get every story value (intents, prompts, factors, queues, retry limits) from Terraform variables filled from the scenario pack. Flow definitions in the module are templates without use-case wording.
3. THE module SHALL find module 08's data actions from module 08's published outputs or a variable. Changing deployment names SHALL need no edits to the flow templates.

### Requirement 7: Tests and evals

**User story:** As a reviewer, I want step 1 tested end to end through Genesys Cloud, so that "works in the demo" is proven, not hoped.

#### Acceptance criteria

1. THE module SHALL include unit tests for template rendering. Rendered flows SHALL contain only scenario values passed in, and SHALL validate with Archy where Archy is installed.
2. THE module SHALL include opt-in sandbox tests that drive a real web messaging session as a guest, and check each outcome required in step 1 (Section 5.2):
   - The persona is verified after disambiguation, with `patient_ref` and intent attached, and routed to the intent's queue.
   - An unknown patient is routed to a person with `attempts_exceeded` after `max_attempts`.
   - The persona's name and date of birth alone, without disambiguation, never produce a match.
   - Participant data contains no verification answers.
3. THE sandbox tests SHALL record verification turn latency through the data action for E12.
4. THE module SHALL pass the module gate: E2, E6, E13, E14 (no patient data in module 08 logs after the sandbox run), E15, its step 1 tests in E5, and E1 and E19 for its README.

## Decisions (resolved 27 Oct 2026)

1. **Intent detection:** a digital bot flow with Genesys Cloud's built-in natural language understanding, trained on the scenario pack's sample utterances. It also asks the verification questions.
2. **Voice:** not in Slice 1. The org has no number for CareConnect yet. Voice moves to Slice 3 with module 06, and the flow logic is written so a call flow can reuse the bot flow.
3. **Test harness:** web messaging guest sessions over WebSocket, with `websockets` pinned as a test-only dependency.
4. **Demo agent:** a maintainer's user is added to the CareConnect queues. The email lives only in the git-ignored parameters file (`frontdoor.agent_email`).
5. **Queue names:** created by the module and suffixed with the deployment, for example "CareConnect Patient Services (demo)".

## Open questions for review (answered above)

1. **Intent detection: Genesys bot flow or keyword matching?** I propose a **digital bot flow** using Genesys Cloud's built-in natural language understanding, trained on the scenario pack's sample utterances. It's GA, it's what Genesys builders expect to see, and it asks for the verification answers as slots. The alternative is simple keyword matching in the inbound message flow, which needs no NLU, but it's less realistic and teaches less.
2. **Voice in Slice 1?** The business intent says voice *or* web messaging. Voice needs a phone number in your org. Does `aws-sandbox-acct` have one you can point at CareConnect? If yes, I'll add an inbound call flow that uses the same bot logic, behind a variable that's off when no number is set. If not, voice moves to Slice 3 with module 06.
3. **Automated tests through web messaging.** I propose driving a real guest session over Genesys Cloud's Web Messaging guest WebSocket API, using one pinned Python package (`websockets`), and reading participant data back with the Platform API. It's the only way to test step 1 end to end without a person. OK to add that dependency, for tests only?
4. **Agent for the demo.** Should the module add a user to the CareConnect queues so you can answer conversations? If yes, which email? It's a parameter and stays in your git-ignored parameters file.
5. **Queue names.** The scenario pack has *CareConnect Patient Services* and *CareConnect Nurse Line*. The module creates them, suffixed with the deployment name (for example "CareConnect Patient Services (demo)"), so it never collides with existing queues and teardown removes only what it made. OK?


## Addendum (Slice 4, 16 November 2026): red flags first, and a voice front door

Approved on 16 Nov 2026 ("yes to all"), after module 05's E8 run showed two gaps:
- a red-flag opening that the front door misreads (for example as a refill) went to the AVA, which never saw the first message;
- voice callers went straight to the Nurse Line with no verification or intent, so triage had nothing to go on.

### Requirement 8: Red flags before anything else

1. WHEN the patient's first message contains a phrase from the scenario's red-flag list (`rules/red-flags.yaml`), THE SYSTEM SHALL tell them they're being connected to a nurse and transfer them to `red_flag_routing.route_to`, before verification and before any self-service.
2. THE SYSTEM SHALL attach `careconnect.intent` = `red_flag_routing.intent`, `careconnect.verified` = `false` and `careconnect.reason_code` = `red_flag_routing.reason_code`, and nothing else.
3. Matching is a plain, case-insensitive substring match (an Architect expression). It may over-escalate; it SHALL NOT need a model.
4. WHERE the red-flag list is empty, nothing changes.

### Requirement 9: Voice front door

1. WHEN a call arrives on the CareConnect number, THE SYSTEM SHALL greet the caller and ask how it can help (speech, the scenario's intents and samples).
2. IF what the caller says first contains a red-flag phrase, THEN THE SYSTEM SHALL transfer to `red_flag_routing.route_to` at once, as in Requirement 8.
3. Otherwise THE SYSTEM SHALL verify the caller by keypad with module 08's `verify_patient` and the scenario's voice verification profile (`voice.verification_profile`: date of birth as 8 digits MMDDYYYY, then the 5-digit ZIP code), up to `verification.max_attempts`. WHEN the bot can't tell what the caller needs (no intent after its retries, or no input), THE SYSTEM SHALL transfer them to `voice.not_understood_route_to` with `voice.not_understood_reason_code`.
4. THE SYSTEM SHALL attach the same `careconnect.*` participant data as web messaging (plus `careconnect.channel` = `voice`), and transfer to the intent's queue, or to `unverified_route_to` with the reason code.
5. Self-service by voice (module 03's AVA) is out of scope.
6. Voice uses Genesys Enhanced TTS (the built-in engine can't run bot flows), and the patient's spoken or keyed answers stay in the flow: never spoken back, never participant data.
7. Module 06's marker (`careconnect.journey_step`) stays on every CareConnect call.

**Verification by keypad (decision 2b, 16 Nov 2026).** The first voice build verified by speech; in a test call the last name was misheard twice and the call went to a person. Keypad verification was then approved with a module 08 change: module 08 now keeps a lookup per named verification profile (`verification_profiles` in the scenario pack, here `voice`: `birth_date` + `postal_code`), and `verify_patient` takes an optional `profile`. Web messaging is unchanged. The same call showed that a red-flag symptom could miss every intent, so the voice bot now also has a red-flag intent trained on the scenario's red-flag phrases, extra `voice_samples` per intent, and a not-understood path to a person.
