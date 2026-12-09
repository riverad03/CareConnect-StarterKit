# Requirements: 09-agent-app (Slice 3)

> Status: approved 2 November 2026 ("accept all recommendations"): every open question takes its recommended option.

## Decisions (2 November 2026)

1. Interaction Widget, limited to the CareConnect Nurse Line and voice; conversation ID from the URL.
2. A dedicated Genesys Cloud OAuth client, Authorization Code with PKCE; the WebSocket authorizer checks the token and the user's participation with the Platform API.
3. EventBridge rules on modules 06 and 07's buses invoke one push function; the app subscribes and gets the backlog.
4. Entity chips under each line, labeled "automated".
5. The reviewed note is edited and copied, never saved.
6. No feedback buttons.
7. Node 22 LTS, pinned in `.nvmrc` and `engines`.
8. Component tests with recorded messages, plus the user's visual check in the sandbox.

## Introduction

Module 09 is the screen of journey step 5, real-time listen and assist (`BUSINESS_INTENT.md` Section 5.2). While a nurse is on a CareConnect call, an app embedded in the Genesys Cloud agent workspace shows:
- the live transcript and the patient's sentiment (module 06);
- the clinical entities found in each line, labeled as automated (module 06);
- the suggested next actions with their sources (module 07);
- the draft call summary after hang-up, for the nurse to review (module 07).

It's a TypeScript and React app, hosted on Amazon S3 and Amazon CloudFront, that receives updates over an Amazon API Gateway WebSocket. Modules 06 and 07 already produce everything it shows. Module 09 adds delivery, sign-in and the UI.

The pattern it teaches: *"Embed your own app in the Genesys Cloud agent workspace, sign the agent in with Genesys Cloud, and push live AWS results to it over a WebSocket."*

Requirements from Section 5.2, step 5:
- WHILE a nurse is on a call, THE SYSTEM SHALL show a live transcript, patient sentiment and suggested next actions in the nurse's workspace.
- THE SYSTEM SHALL ground suggested answers in the CareConnect knowledge base and show the source (module 07 grounds them; module 09 shows the source).
- WHEN the call ends, THE SYSTEM SHALL produce a call summary for the nurse to review (module 07 produces it; module 09 shows it).

## What was checked (2 November 2026)

- **Embedding:** Genesys Cloud has two Client App types. A standalone Client App is one app page in the workspace. An **Interaction Widget** gets its own instance for each interaction, can be limited to certain queues and media types, and receives the conversation ID in its URL. The Client App SDK works in both.
- **Inputs:** module 06 publishes `UtteranceAnalyzed` and `CallEnded` (IDs only) and keeps the text in its transcript table. Module 07 publishes `AssistSuggested` and `CallSummarized` (IDs only) and keeps the text in its assist table. Module 09 reads the text through their declared outputs.
- **No domain needed:** CloudFront's default `*.cloudfront.net` domain gives HTTPS, which Genesys Cloud requires for embedded apps.
- **Not checked yet:** whether the sandbox org has the Interaction Widget integration type installed. This needs the Genesys OAuth credentials stored again (module 12), and is checked at the start of the build.
- **Local tools:** Node.js 18.20.2 is installed. Node 18 is past end of life (April 2025). See open question 7.

## Glossary

- **Agent app:** the module 09 web app, shown inside the Genesys Cloud agent workspace.
- **Live feed:** the WebSocket messages for one conversation: utterances, sentiment, suggestions and the summary.
- **Backlog:** what's already stored for a conversation when the app opens (the call so far).

## Requirements

### Requirement 1: Embedded in the agent workspace

**User story:** As a nurse, I want the assist panel next to the call, without opening another tool.

1. THE module SHALL create the Genesys Cloud Client App integration with CX as Code, limited to the CareConnect Nurse Line (open question 1 decides the type).
2. THE app SHALL open on the conversation the nurse is handling and SHALL switch when the nurse switches interactions.
3. THE app SHALL label everything from modules 06 and 07 as automated or AI-generated, and SHALL NOT present it as a diagnosis.

### Requirement 2: Sign-in and access

**User story:** As an admin, I want only the agent on a call to see that call's transcript and suggestions.

1. THE app SHALL sign the nurse in with Genesys Cloud (open question 2 decides how) and SHALL NOT use a shared key or an open endpoint.
2. THE WebSocket SHALL accept a subscription to a conversation only from a signed-in Genesys Cloud user who is a participant on that conversation (checked with the Platform API).
3. THE module SHALL NOT store the user's Genesys Cloud token. Connections hold the user ID, conversation ID and an expiry only.

### Requirement 3: Live feed

**User story:** As a nurse, I want each line, the sentiment and suggestions to appear as the call happens.

1. WHEN the app subscribes to a conversation, THE module SHALL send the backlog: the transcript so far, the latest sentiment, suggestion sets and the summary if there is one.
2. WHEN module 06 publishes `UtteranceAnalyzed` or `CallEnded`, or module 07 publishes `AssistSuggested` or `CallSummarized`, THE module SHALL push the matching update to every connection subscribed to that conversation (open question 3 decides how).
3. EACH update SHALL be idempotent, so the app can apply a repeat or an out-of-order delivery without showing a line twice.
4. THE app SHALL reconnect after a dropped connection and fetch the backlog again.
5. Time from `AssistSuggested` on the bus to the update sent on the WebSocket SHALL be p95 ≤ 500 ms (part of E12; proposed).

### Requirement 4: Summary review

**User story:** As a nurse, I want to review and correct the draft note, then use it in my wrap-up.

1. WHEN `CallSummarized` arrives with `status = ready`, THE app SHALL show the summary's sections, labeled "AI-generated draft, review before use".
2. THE nurse SHALL be able to edit the draft in the app and copy it (open question 5 decides whether anything is saved).
3. THE module SHALL NOT write AI-generated text to Genesys Cloud without the nurse's action (module 07 decision 5).

### Requirement 5: Data handling

1. Transcript, suggestion and summary text SHALL travel only over the authenticated WebSocket (TLS), never on an event bus.
2. Logs SHALL hold connection IDs, conversation IDs, user IDs, message types and timings, never text (E14).
3. Stored connection records SHALL use the module's customer-managed key and expire (DynamoDB TTL).
4. THE app SHALL keep text in memory only: no local storage, no analytics, no third-party scripts.
5. The CloudFront distribution SHALL serve only the app's files, with security headers (content security policy, frame ancestors limited to Genesys Cloud).

### Requirement 6: Cost and teardown

1. Idle cost SHALL be near zero: API Gateway WebSocket, Lambda and DynamoDB on demand; S3 and CloudFront billed per use.
2. THE README Cost section SHALL give idle cost and the cost of a typical call.
3. Teardown SHALL remove the integration, distribution, bucket, API, functions, rules, table and key (E15).

### Requirement 7: Evals

1. Module gate: E2, E6, E13, E14, E15.
2. E5 step 5 (screen part): with the app open during a scripted call, the transcript, sentiment and at least one suggestion with its source appear during the call, and the summary appears after hang-up.
3. E12 (part): `AssistSuggested` on the bus to the WebSocket update, p95 ≤ 500 ms. With modules 06 and 07, this measures utterance to suggestion on screen.
4. Access test: a subscription for a conversation the user isn't on is refused.
5. E19 and E1: README in the blueprint format.

## Open questions

1. **Client App type.** Options:
   - **a. (recommended)** Interaction Widget, limited to the CareConnect Nurse Line queue and voice. It opens with each call and gets the conversation ID from its URL (`{{gcConversationId}}`), so the nurse does nothing.
   - **b.** Standalone Client App. One page in the workspace that follows the active call through the Client App SDK. More code, and the nurse has to open it.
2. **Sign-in.** Options:
   - **a. (recommended)** A dedicated Genesys Cloud OAuth client with the Authorization Code grant and PKCE, created by the module. The app gets a token for the signed-in nurse, and the WebSocket authorizer checks it with the Platform API (`/api/v2/users/me`, then the conversation's participants). No secret in the browser.
   - **b.** The older implicit grant. Simpler, but Genesys and OAuth guidance now prefer PKCE.
3. **Delivery.** Options:
   - **a. (recommended)** EventBridge rules on modules 06 and 07's buses invoke one push function. It looks up subscribed connections and reads the text from their tables, then posts to API Gateway. The app subscribes after connecting, and gets the backlog in reply.
   - **b.** The app polls an HTTP API every second. Simpler, but it doesn't match step 5's WebSocket design and is slower.
4. **Entities.** Should the transcript highlight the medications and conditions Comprehend Medical found? Proposal: yes, as small chips under each line, labeled "automated".
5. **Saving the reviewed note.** Options:
   - **a. (recommended)** Copy only. The nurse edits, then copies the note into the wrap-up. Nothing is saved, which keeps the demo free of a second copy of the note.
   - **b.** Save the reviewed note to module 07's table, marked as reviewed by the nurse.
6. **Feedback on suggestions** (thumbs up or down). Proposal: not now. It would need a store and a use for the data; the E9 human review covers quality for the demo.
7. **Node.js version.** The build needs Node.js and npm. Node 18 is past end of life. Proposal: target Node 22 LTS (pinned in `.nvmrc` and `package.json` `engines`), and you install it (for example `brew install node@22`). Alternatively, I keep Node 18 compatible and note it as a known limitation.
8. **Visual check.** Proposal: the sandbox test checks the WebSocket messages, and a component test (Vitest and React Testing Library) checks the screen with recorded messages. You confirm the real panel in the workspace during the scripted call.
