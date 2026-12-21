# CareConnect: Intent and Build Specification

| | |
|---|---|
| Version | 1.1 |
| Date | 20 December 2026 |
| Maintained by | CareConnect maintainers |
| Status | All 12 modules and the ServiceNow connector are built. Module 04's evidence investigation for prior authorization is built and sandbox-tested with synthetic data (December 2026). The journey release (Slice 6) is in progress. Targets marked (proposed) are working targets, open to feedback (Section 10.2). |
| License | MIT |

> **Demo only.** CareConnect uses synthetic data. It is not HIPAA compliant as delivered and is not production ready. Using real PHI needs BAAs with AWS and Genesys, HIPAA-eligible services and your own compliance review.

## How to use this document

This document explains what CareConnect is for, how it is built, and how we check that it does what it says. It is written for three kinds of reader:

- **People learning how Genesys Cloud and AWS work together.** Read Sections 1, 3 and 5 for the story and the patterns, then open any module README.
- **Builders and contributors.** Sections 4 and 6 give the rules and the architecture; Section 7 explains how each module is tested before it is called done.
- **Coding agents such as Kiro.** This file is the source input for the specs in `.kiro/specs/`. Requirements in Section 5.2 are written in EARS form (WHEN … THE SYSTEM SHALL …) so they can be used directly.

### Using it with Kiro

- Reference this file in every spec session (`#BUSINESS_INTENT.md`).
- One Kiro Feature Spec per module, grouped by build slice (Section 6.3), using the Requirements-First workflow. Cross-cutting work (repo skeleton, module contract, parameters schema) gets its own spec.
- Carry the outcome requirements in Section 5.2 into each spec's `requirements.md`.
- Turn the evals in Section 7 into tasks and automated tests in each spec's `tasks.md`. A module is not done until its evals pass.

When this document conflicts with itself, apply this order: Principles (Section 4), then Goals (Section 2), then Build approach (Section 6). If a question still isn't answered, stop and ask the maintainers (open an issue). Don't guess.

## 1. Intent

### 1.1 Intent statement

CareConnect is an open-source, hands-on reference for using **Genesys Cloud and AWS together**, set in healthcare. It does two jobs at once:

- **A believable end-to-end story.** One synthetic patient journey, from the first contact to follow-up and analytics, that shows what the two platforms do together, including the agentic capabilities Genesys announced at Xperience 2026.
- **A library of reusable patterns.** The code is organized as independent integration modules. Each one teaches one Genesys ↔ AWS pattern, can be deployed and tested on its own, and can be copied into someone else's project.

Anyone with **a Genesys Cloud org and an AWS account** can clone it, read how a pattern works, deploy one module in under an hour, run the whole journey, or take the single module they need.

### 1.2 The problem it solves

- **The integration points are hard to see.** Genesys and AWS each document their own features well, but it's hard to see where a Genesys flow, bot or event actually meets an AWS service, and what happens at runtime.
- **Builders rebuild the same plumbing.** Data actions, EventBridge integrations, bots, sentiment and GenAI assist get rebuilt from scratch for each project and each demo.
- **Healthcare raises the bar.** Patient data needs guardrails, minimum-field access, encryption and no PHI in logs. Most samples skip this; CareConnect builds it in from the start.
- **The platforms are moving fast.** Agentic Virtual Agent (AVA), Navigator, Orchestrator, Contextual Intelligence, AI Control Plane and A2A interoperability are new or arriving soon. Builders need a working reference that uses what is generally available today and shows where the new capabilities will plug in.

### 1.3 Narrative + reusable content

CareConnect has two layers, and they stay separate:

| Layer | What it is | Changes how often |
|---|---|---|
| Narrative | The 8-step patient journey and the specific use cases in each step | Often. Use cases are illustrative and easy to change. |
| Reusable content | Integration modules, shared helpers, infrastructure as code | Rarely. Changes only when a pattern or platform capability changes. |

All story-specific content (use cases, prompts, AVA specs, tool definitions, rules, synthetic data, demo script) lives in a **scenario pack**. Module code never contains use-case specifics. A new use case or a new industry means a new scenario pack, not new code.

Optional integrations with third-party systems (Section 5.5) are a separate, clearly marked **connector** area. They are never required to run any module or the journey.

### 1.4 What you will learn

Each module shows one point where Genesys Cloud and AWS meet. The module README links to the exact file and lines.

| Genesys Cloud side | AWS side | Module |
|---|---|---|
| Digital bot flow and Web Services data actions | Amazon API Gateway and AWS Lambda in front of a FHIR-shaped EHR | 01, 08 |
| Amazon EventBridge integration (conversation events) | EventBridge rules, Lambda, DynamoDB, processed exactly once into workitems | 02 |
| Agentic Virtual Agent (AVA) tools | Lambda tools that enforce patient confirmation | 03 |
| AVA delegating to another agent | An A2A agent on Amazon Bedrock AgentCore Runtime, with governed Bedrock calls | 04 |
| Process automation trigger and Architect workflow | AWS Step Functions triage, results returned as participant data | 05 |
| Voice transcription events | Amazon Comprehend and Amazon Comprehend Medical | 06 |
| The agent's live call | Amazon Bedrock Knowledge Bases (S3 Vectors) for grounded suggestions and a draft summary | 07 |
| Client App (Interaction Widget) in the agent workspace | API Gateway WebSocket, S3 and CloudFront | 09 |
| Agentless messaging and outbound campaigns | Amazon EventBridge Scheduler | 10 |
| Analytics APIs (Lakehouse when licensed) | Amazon S3, AWS Glue and Amazon Athena | 11 |
| AI Control Plane and Audit API | Amazon Bedrock Guardrails, AWS KMS, Secrets Manager, CloudTrail | 12 |

## 2. Goals and success measures

Each goal links to the evals that prove it (Section 7). Targets marked (proposed) are working targets (Section 10.2).

### 2.1 Builder goals

| ID | Goal | Measure | Target | Evals |
|---|---|---|---|---|
| B1 | Get a working pattern running fast | Time from a fresh clone to a running module, or to the running journey, in your own org and account | One module: ≤ 30 min. Full journey: ≤ 1 working day (proposed) | E1, E18 |
| B2 | Builders reuse the patterns in their own work | People outside the build team who adapt at least one module using only its README | 3 of 3 pilot builders (proposed) | E2, E17, E20 |
| B3 | Understand an integration without deploying it | Module READMEs that show where Genesys meets AWS (file and lines) and what happens at runtime | 12 of 12 modules | E17, E19 |
| B4 | The narrative stays useful as use cases change | Files touched to change a use case | Changes confined to the scenario pack | E3 |
| B5 | The content is credible with technical audiences | Capability claims that don't match documented status | 0 | E19 |
| B6 | Each module is useful on its own | Modules that deploy and pass their tests alone, and after being copied out of the repo | All modules | E1, E2, E17 |

### 2.2 Product goals

| ID | Goal | Evals |
|---|---|---|
| P1 | The full 8-step journey can be demoed end to end in one Genesys org and one AWS account, with no third-party accounts | E5, E18 |
| P2 | Every module can be deployed, tested and understood on its own, including after it is copied out of the repo | E2, E6, E17 |
| P3 | One parameters file retargets the app to a new org or account; no source edits | E4, E13 |
| P4 | Safe by default: synthetic data only, least-privilege access, encryption on, governed AI | E10, E13, E14, E21 |
| P5 | AI behavior is reliable and stays within its intended scope | E7, E8, E9, E10, E11, E21 |
| P6 | Cheap to leave running, and teardown leaves nothing billable | E15, E16 |
| P7 | Responsive enough for a live voice demo | E12 |
| P8 | Ready for public use: MIT-licensed, each module documented in the Genesys blueprint format | E17, E19 |

## 3. Who it is for

| Persona | What they need | Success for them |
|---|---|---|
| Learner (anyone curious about Genesys + AWS) | To understand one integration pattern, without deploying | They see where Genesys meets AWS in a module, and what happens at runtime, in a few minutes with no accounts. |
| Builder or customer developer | Working code for one integration | They copy one module folder into their project and adapt it in an afternoon. |
| Solution consultant or architect (Genesys, AWS or partner) | A credible demo, fast | The demo runs in their org the same day, and they can tell the story without reading code. |
| Contributor | A clear way to extend it | They add a module, connector or scenario pack by following the documented contract. |
| Someone working through a coding agent (for example Kiro) | To ask an agent to deploy, try or adapt a module, and trust what it does | The agent finds the right path, stays inside the safety rules, and stops for anything destructive or a missing prerequisite. |

### 3.1 How people use CareConnect

Early sandbox runs showed that what slows people down is mostly outside the module code: org licences and features, OAuth roles, the region, tool versions, a phone number shared between routes, a browser tab opened before a widget existed, test chats left in queues, and synthetic test data used up by earlier runs. So the repository is organized around what the reader wants to do.

**Four doors.** The repository front page (root `README.md`) is organized by goal, not by module number. Each door states up front what it needs and how long it takes.

| Door | For | Needs | Target time | Evals |
|---|---|---|---|---|
| **Explore** | Learners, architects, anyone deciding whether to go further | Nothing: no accounts | Minutes per module | E17, E19 |
| **Try one pattern** | Builders, learners | The foundation (modules 12 and 08, deployed once) plus one module and its sample-input driver | ≤ 30 minutes for one module, foundation included (B1) | E1, E2, E17 |
| **Run the journey** | Solution consultants, architects | All modules, in the documented order | ≤ 1 working day (B1) | E1, E5, E18 |
| **Make it yours** | Builders, contributors | A new scenario pack, or a copied module folder | An afternoon (B2) | E2, E3, E17 |

What each door provides:

- **Explore.** Every module README shows, near the top, the point where Genesys and AWS meet (the file and lines), what happens at runtime in numbered steps that match the diagram, and a short recording or a captured example of it working (synthetic data only). Reading it needs no account.
- **Try one pattern.** Modules 12 (governance) and 08 (EHR data) form a small **foundation** that is deployed once. Every other module needs only the foundation. A dependency on another module that exists only because of the journey (events, queues, wrap-up codes, participant data) is optional. A module without its upstream module uses a stand-in resource or an override variable, plus a **sample-input driver** inside the module folder that replays the upstream events from the module's own JSON Schema examples. For example, you can try module 07 without modules 06 and 01 or a phone call. Each README gives one command to deploy the module with the foundation and one to send sample input. Where the Genesys channel itself is the lesson (a real message conversation for module 03, or a live call for module 06), the README says so. The design options are in `.kiro/specs/00-standalone-modules/`.
- **Run the journey.** A **preflight check** runs before the first deploy and fails, without changing anything, when something is missing: the parameters file, the org features and licences the chosen modules need (Section 8.3), the OAuth client's roles, Bedrock model access in the Region, and local tool versions. A **demo mode** command prepares the deployment for the next demo: it removes eval-created test records (never the loaded synthetic patients), clears test conversations from the CareConnect queues, sets the demo agent's presence, and points to the first step of the demo script.
- **Make it yours.** The scenario pack is the main way to change the story (Principle 4). Two packs (`careconnect-health` and `careconnect-labs`) and the scenario-swap check (E3) prove that swapping a pack needs no module code changes. `journey/README.md` gives the steps to write a new pack.

**Working through a coding agent.** Many technical readers will hand the repository to a coding agent, and the repository supports this on purpose. `AGENTS.md`, alongside the Kiro steering files, names the four doors, the safety rules (synthetic data only, no secrets in files, ask before destroying or deleting anything, confirm the target account) and the commands for each door. The runbook and each README stay readable by both people and agents.

**Rules for every door:**
- The healthcare data rules, the demo-only and not-HIPAA-compliant notes, and capability status labels (E19) appear in every door, not only in the runbook.
- Every door tells the reader what is billable while it's deployed and how to tear it down (P6, E15).
- A door that needs an org feature or licence says so before the reader starts.

## 4. Principles (rules for deciding)

1. **Teach, don't impress.** People will read this code more than they run it. Prefer the obvious implementation, and comment the point where Genesys and AWS meet.
2. **Every module stands alone.** A module never imports code from outside its own folder. Shared helpers are copied into each module (Section 6.1). Modules can depend on another module's *deployed outputs* (for example, the EHR endpoint from module 08), declared in the manifest, but never on its code.
3. **Two accounts are enough.** Everything required runs on a Genesys Cloud org and an AWS account. Third-party systems are optional connectors, off by default.
4. **Configuration, not code.** Parameters retarget the deployment; the scenario pack changes the story.
5. **Real capabilities only.** Use documented features. Put anything announced but not yet generally available (GA) behind an adapter interface with a working GA path, and label it. Build the non-GA path only after the capability ships.
6. **Safe by default.** Synthetic data, least privilege, encryption, governed model calls, no secrets in code.
7. **Cheap and disposable.** Default to low idle-cost services. Every module tears down cleanly.
8. **Jumpstart, not turnkey.** Follow the Genesys blueprint model: show how, don't operationalize. Mark shortcuts as demo-only.
9. **Ship in slices.** Each module is usable on its own as soon as it passes its gate; the full journey ties them together.

## 5. What CareConnect does

### 5.1 The v1 scenario: "CareConnect Health"

A synthetic health system. The demo patient (a synthetic persona) contacts CareConnect Health. One conversation moves through eight steps, and each step shows one or more integration patterns.

### 5.2 Patient journey and outcome requirements

The requirements below describe the v1 scenario. Use-case wording (refills, scheduling, prior authorization) comes from the scenario pack, so changing it must not need code changes.

"EHR store" means the module 08 backend: DynamoDB by default, with HealthLake or an external FHIR R4 endpoint as options. All requirements must pass on the default backend.

Requirements that start with "WHERE <capability> is enabled" describe adapter paths. In v1, the adapter interface and flag exist and the GA path is built and tested. The adapter path is built when the capability ships (Section 6.2).

#### Step 1: Intelligent front door

Genesys: Navigator (adapter; expected GA before Jan 2027), Contextual Intelligence, digital bot flow, data actions · AWS: Amazon API Gateway (default) or IAM cross-account role, AWS Lambda, EHR store · Modules: 01, 08 · Slice: 1

Data actions reach AWS through Web Services Data Actions and Amazon API Gateway by default. AWS Lambda Data Actions with a cross-account IAM role are an option (`genesys_transport`), for accounts that allow roles trusted by Genesys Cloud's AWS account. Some managed AWS accounts automatically deny them.

- WHEN a patient contacts CareConnect by voice or web messaging, THE SYSTEM SHALL verify the patient against EHR data through a data action before any self-service action.
- WHEN the patient is verified, THE SYSTEM SHALL attach the patient reference and detected intent to the conversation.
- IF the patient can't be verified or matches more than one record, THEN THE SYSTEM SHALL route to a person with the reason attached.
- WHERE Navigator is enabled, THE SYSTEM SHALL use it for intent and routing; otherwise an Architect inbound flow SHALL provide the same outcome.

#### Step 2: Agentic self-service

Genesys: Agentic Virtual Agent (AVA) on the APT-2 large action model · AWS: AWS Lambda tools, Amazon Bedrock AgentCore Gateway (MCP, adapter), EHR store, Genesys Enhanced TTS for voice · Modules: 03, 08 · Slice: 4

- WHEN a verified patient asks for a prescription refill, THE SYSTEM SHALL check eligibility, confirm with the patient, and record the request in the EHR store.
- WHEN a verified patient asks to book an appointment, THE SYSTEM SHALL offer available slots and book the one the patient chooses.
- THE SYSTEM SHALL NOT complete any action that changes a record without the patient's explicit confirmation.
- IF a request falls outside AVA's defined tools, THEN THE SYSTEM SHALL hand off to a person with the conversation context.

#### Step 3: Multi-agent collaboration (A2A)

Genesys: AVA A2A (adapter; expected Nov 2026–Jan 2027), Contextual Intelligence · AWS: Amazon Bedrock AgentCore Runtime (A2A server), AgentCore Identity, Amazon Bedrock, AWS Lambda · Module: 04 · Slice: 5 · Optional connector: ServiceNow (Section 5.5)

- WHEN a requested procedure requires prior authorization, THE SYSTEM SHALL delegate the check to an AWS-hosted agent and give the patient the result in the same conversation.
- WHILE a task is delegated, THE SYSTEM SHALL keep the patient's context and pass the delegated agent only the fields it needs.
- WHERE AVA A2A is not enabled, THE SYSTEM SHALL reach the same outcome through a data action that calls the AgentCore agent.
- WHEN a benefits case is needed, THE SYSTEM SHALL create it in the EHR store as a labeled stand-in. WHERE the ServiceNow connector is enabled, THE SYSTEM SHALL open the case in ServiceNow instead.

**Evidence investigation (module 04, on by default; `investigation.enabled`).** Some prior authorization rules turn on a fact the structured record can't answer. AWS: Step Functions, a second AgentCore Runtime (the investigator), Amazon Bedrock with module 12's evidence guardrail, DynamoDB, S3, optionally AgentCore Gateway (MCP) for document reads · Genesys: data actions (version 2 check and result), prior authorization reviewers (any user holding a Genesys Cloud role, working the pack's queue), Task Management workitems, a queue named by the pack.
- WHEN a needed fact is unknown in the structured record, THE SYSTEM SHALL run a bounded, read-only search of that patient's synthetic documents for that one criterion, and SHALL NOT decide anything from what it finds.
- THE SYSTEM SHALL check every citation against the stored document version (scope, subject, date and freshness, hash, offsets) before a person sees it, and SHALL withhold any passage a guardrail blocks.
- THE SYSTEM SHALL turn a candidate into a fact only when a prior authorization reviewer, holding the scenario's reviewer role, accepts it; only then SHALL the unchanged rules decide.
- WHEN a check opens a review (evidence found, or no answer), THE SYSTEM SHALL answer with needs_person true and the pack's fixed hold wording, and the AVA SHALL say it and hand the patient to the scenario's escalation queue (December 2026).
- WHEN any review is created, THE SYSTEM SHALL create it unassigned, and SHALL create one workitem in the scenario's escalation queue when the review has no live chat, or when the patient's chat ends with the review still open (never while the specialist has the live chat), and SHALL let any user whose Genesys Cloud token resolves to a holder of the scenario's reviewer role list, view and decide it (the role is checked on every call and at recheck time, and one decision wins a race). `investigation.reviewer_user_id`, when set, SHALL only be the workitem's preferred agent.
- THE SYSTEM SHALL show the specialist the review for the chat in a panel next to it (an Interaction Widget on web chats in the escalation queue, shown to a group the module creates), SHALL let the specialist decide it there, and SHALL offer the pack's fixed result wording to send into the chat (or to copy). THE PANEL's review route SHALL require the reviewer role and that the caller is an agent on that conversation, checked with Genesys Cloud on every call. Every AI finding in the panel SHALL carry the AI-generated label.
- WHILE a review is open, THE SYSTEM SHALL tell the patient in fixed wording from the scenario pack that documents need review, and SHALL NOT promise approval, coverage, payment, a call-back or a time.
- WHEN a review isn't answered within the scenario's time limit, THE SYSTEM SHALL end it as unresolved, never as an answer.

#### Step 4: Adaptive orchestration

Genesys: Orchestrator (adapter; expected GA before Apr 2027), Contextual Intelligence, routing · AWS: AWS Lambda, AWS Step Functions, Amazon Bedrock, Amazon DynamoDB · Module: 05 · Slice: 4

- WHEN a patient reports symptoms that match the triage criteria, THE SYSTEM SHALL run a triage workflow and route the case to a nurse with a summary and the triage result attached.
- THE SYSTEM SHALL always escalate to a person when triage criteria are met; it SHALL NOT keep the patient in self-service.
- THE SYSTEM SHALL label AI output as AI-generated and SHALL NOT present it as a diagnosis.
- WHERE Orchestrator is not enabled, an Architect workflow SHALL provide the same outcome.

#### Step 5: Real-time listen & assist

Genesys: voice transcription (low latency) with transcription events through the Amazon EventBridge integration, Client App in the agent workspace · AWS: Amazon EventBridge, AWS Lambda, Amazon Comprehend Medical, Amazon Comprehend, Amazon Bedrock (with a knowledge base), Amazon API Gateway WebSocket · Modules: 06, 07, 09 · Slice: 3

- WHILE a nurse is on a call, THE SYSTEM SHALL show a live transcript, patient sentiment and suggested next actions in the nurse's workspace.
- THE SYSTEM SHALL ground suggested answers in the CareConnect knowledge base and show the source.
- WHEN the call ends, THE SYSTEM SHALL produce a call summary for the nurse to review.

#### Step 6: Governed AI

Genesys: AI Control Plane · AWS: Amazon Bedrock Guardrails, AWS KMS, AWS Secrets Manager, AWS CloudTrail, Amazon CloudWatch · Module: 12 · Slices: 1 (baseline), 2 (complete)

- THE SYSTEM SHALL apply the PHI guardrail to every AWS-hosted (Amazon Bedrock) model call that includes patient context. Genesys-hosted models (AVA) SHALL use Genesys guardrails configured from the scenario pack and be governed by the AI Control Plane, and their tools SHALL return only the fields they need.
- WHERE a model call reads only document text and never writes to a patient (module 04's investigator, verifier, red-team entry point and document connector), THE SYSTEM MAY use the evidence guardrail: the PHI guardrail minus the topics the scenario lists in `governed_ai.evidence_excluded_topics`. Every patient-facing call SHALL keep the PHI guardrail.
- THE SYSTEM SHALL record every AI action and its outcome for audit, on both the Genesys and AWS sides.
- THE SYSTEM SHALL encrypt all stored patient data with a customer-managed key.

#### Step 7: Event-driven follow-up

Genesys: EventBridge integration, outbound messaging · AWS: Amazon EventBridge, AWS Lambda, Amazon DynamoDB, Amazon EventBridge Scheduler · Modules: 02 (Slice 1), 10 (Slice 3)

- WHEN a conversation is wrapped up, THE SYSTEM SHALL create the care-plan tasks defined by the scenario and schedule the follow-up reminders.
- WHEN a reminder is due, THE SYSTEM SHALL send it to the patient on the channel set in the parameters file: open messaging (default), voice or SMS. Web messaging can't receive agentless messages after the visitor's session ends.
- THE SYSTEM SHALL process each event once, even when the event is delivered more than once.

WhatsApp is not part of v1. The module 10 README documents how to add it as a channel.

#### Step 8: Lakehouse insight loop

Genesys: Lakehouse data extraction API (analytics details APIs until licensed), AVA tuning · AWS: Amazon EventBridge Scheduler, AWS Lambda, Amazon S3, AWS Glue, Amazon Athena, Amazon QuickSight (optional) · Module: 11 · Slice: 5

- THE SYSTEM SHALL land new conversation facts in the S3 data lake on a schedule. With the Lakehouse source, files SHALL be copied before they expire (they are kept for 72 hours).
- THE SYSTEM SHALL provide ready-made Athena queries for AVA containment, escalation reasons and flow outcomes.
- THE SYSTEM SHALL document how these findings feed AVA tuning, with a person approving each change.

### 5.3 Module catalog (v1)

| # | Module | Genesys side | AWS side | Steps | Slice |
|---|---|---|---|---|---|
| 01 | Front door / serverless data actions | Digital bot flow (NLU), web messaging, data actions, Navigator (adapter) | SSM (reads module 08's outputs) | 1, 5 | 1 (voice entry for step 5: 3) |
| 02 | Event streaming & automation | EventBridge integration, Task Management (workitems) | EventBridge, Lambda, DynamoDB, SQS | 7 | 1 |
| 03 | Agentic self-service | AVA (APT-2) | Lambda tools, AgentCore Gateway (adapter) | 2 | 4 |
| 04 | Multi-agent interoperability | AVA A2A (adapter); evidence investigation: data actions, reviewer role, Task Management | AgentCore Runtime, Bedrock; evidence investigation: Step Functions, a second AgentCore Runtime, DynamoDB, S3, AgentCore Gateway (option) | 3 | 5 (investigation: December 2026) |
| 05 | Orchestration & context | Orchestrator (adapter), Contextual Intelligence | Step Functions, Bedrock, DynamoDB | 4 | 4 |
| 06 | Real-time transcription & sentiment | Voice transcription, EventBridge integration (transcription topic) | EventBridge, Lambda, Comprehend Medical, Comprehend | 5 | 3 |
| 07 | GenAI agent assist & summary | Agent workspace | Bedrock, knowledge base | 5 | 3 |
| 08 | Backend / EHR data | Web Services or AWS Lambda Data Actions | API Gateway, Lambda, DynamoDB (default), HealthLake (option), external FHIR R4 (option) | 1, 2, 3 | 1 |
| 09 | Embedded agent app | Client App, Platform SDK | S3, CloudFront, API Gateway WebSocket | 5 | 3 |
| 10 | Proactive engagement | Agentless messaging (open messaging, SMS), agentless outbound voice campaigns | EventBridge Scheduler, Lambda, API Gateway | 7 | 3 |
| 11 | Lakehouse analytics | Analytics details APIs; Lakehouse data extraction API when licensed | S3, Glue, Athena, QuickSight (optional) | 8 | 5 |
| 12 | Governance & compliance | AI Control Plane, Audit API | Bedrock Guardrails (PHI guardrail; evidence guardrail for document reads), KMS, Secrets Manager, CloudTrail | 6 | 1–2 |
| — | Infrastructure as Code | CX as Code (Terraform) | Terraform AWS provider | all | 1 |

### 5.4 Scenario pack

The scenario pack (`journey/`) contains everything story-specific: the organization and persona, the use cases per step, AVA specs, tool definitions, prompts, triage and payer rules, knowledge base documents, Synthea-generated FHIR data and the demo script. A loader puts the synthetic data into whichever EHR backend is selected. Swapping the pack changes the story without changing module code.

Synthea runs locally and needs no account.

### 5.5 Optional third-party connectors

Connectors add realism for audiences that use these systems. They are never required, they are off by default, and every requirement and eval must pass with all of them off. Each connector lives under `connectors/<name>/` with its own README, prerequisites, deploy, teardown and a note on the free tier's limits.

All of these have free developer tiers. Free tiers can hibernate, expire or have usage limits, and their terms change. Check current terms before relying on one.

| Connector | Free option | Where it plugs in | Known limits | Status |
|---|---|---|---|---|
| ServiceNow | Personal Developer Instance | Step 3 benefits case (module 04) | Hibernates when idle and is reclaimed after a period of no use | Built (v1) |
| External FHIR R4 | SMART Health IT or HAPI FHIR public test servers; open.epic and Oracle Health (Cerner) sandboxes | Module 08 backend option | Public servers are shared: synthetic data only. Epic and Cerner sandboxes have fixed test patients and are mostly read-only, so write steps (refill, booking) fall back to a labeled stand-in | Built (v1, as a module 08 backend) |
| WhatsApp | Meta Cloud API test number | Module 10 channel | Small set of verified recipients; connecting to Genesys needs a business setup | Later |
| Salesforce | Developer Edition (Health Cloud is a time-limited trial) | Front-door CRM context | Not in the v1 story | Later |

### 5.6 Out of scope for v1

- Production readiness: high availability, load testing, multi-region.
- Real patient data, or any claim that the demo is HIPAA compliant as delivered.
- A custom UI beyond Genesys Cloud itself and one embedded Client App.
- Every Genesys and AWS feature. v1 covers the 12 modules above.
- Adapter paths for capabilities that are not yet GA (built when each ships).
- Required third-party systems of any kind. WhatsApp and Salesforce connectors.
- Replacing existing Genesys blueprints. CareConnect links to them where they go deeper.

## 6. Build approach

### 6.1 Architecture approach

| Decision | Approach | Why |
|---|---|---|
| Repository | One monorepo with a fixed folder layout (below). Each module folder follows the Genesys blueprint format so it can be used, or mirrored, on its own | Builders find, copy and understand one pattern at a time (B6) |
| Story vs. code | Scenario pack under `journey/`; modules read scenario values from deployed configuration, never from the pack directly | Keeps modules reusable when use cases change (B4) |
| Configuration | One parameters file per deployment, checked against a schema before every deploy; secrets in AWS Secrets Manager | Retarget without source edits (P3) |
| Infrastructure | Terraform for both sides: CX as Code for Genesys, the AWS provider for AWS; one Terraform root per module | One toolchain, one deploy command and one teardown per module; Genesys builders already know CX as Code |
| Shared code | Small helpers (configuration, Genesys API client, contracts, governed Bedrock calls, logging) live in `shared/` as the source of truth and are copied into each module's `lib/` by a sync script. CI fails if a copy drifts from the source | Consistency without coupling; a copied module works without the rest of the repo (P2) |
| EHR backend | One EHR interface with three backends: DynamoDB with FHIR-shaped records (default), HealthLake, external FHIR R4 | Low idle cost and fast deploy by default (P6, B1); realistic FHIR when wanted |
| Capabilities that aren't GA yet | An adapter interface and flag per capability. v1 builds and tests the GA path; the flag defaults to it. The other path is built and tested when the capability ships | The demo works today, claims stay accurate (B5), and v1 isn't written against moving documentation |
| Third-party systems | Optional connectors under `connectors/`, off by default (Section 5.5) | Two accounts are enough (Principle 3) |
| Languages | Python for Lambdas and the AWS-hosted agent; TypeScript/React for the Client App | Common, readable choices for the audience |
| CI | GitHub Actions | The repo is published on GitHub |
| Security baseline | Least-privilege IAM per function, customer-managed KMS key, PHI guardrail on every Bedrock call (Genesys guardrails for AVA), no patient data in logs, all resources tagged `project=careconnect` | Safe by default (P4); clean teardown checks (E15) |

#### Repository layout

```
careconnect/
├── BUSINESS_INTENT.md           # This file: intent, requirements, build approach, evals
├── README.md                    # The four doors, journey overview, module map, prerequisites
├── AGENTS.md                    # Entry point for coding agents
├── RUNBOOK.md                   # From-scratch deploy, verification and teardown
├── modules/
│   └── NN-<name>/               # One per module; follows the module contract
│       ├── README.md            # Blueprint-format README (Section 6.5)
│       ├── module.yaml          # Manifest
│       ├── architecture.mmd     # Numbered flows (Mermaid)
│       ├── infra/               # Terraform root (Genesys + AWS)
│       ├── src/
│       ├── lib/                 # Vendored copy of the shared helpers this module uses
│       ├── schemas/             # JSON Schemas for every payload
│       └── tests/
├── shared/                      # Source of truth for vendored helpers
├── journey/                     # Scenario packs
├── connectors/                  # Optional third-party connectors
├── params/                      # Parameters schema and example file
├── scripts/                     # Repo checks, deploy helpers, release evals
└── .github/workflows/
```

#### Module manifest (`module.yaml`)

Each manifest declares: module ID and name, journey steps, deployed-output dependencies on other modules, required Genesys org features, AWS services used, adapter flags and their active path, optional connectors, and the shared helpers vendored into `lib/`. The full contract is in `modules/README.md`.

### 6.2 Capability status and fallbacks (as of November 2026)

Check this table again before relying on a capability, and update it when one ships. In v1, only the "Default (GA) path" column is built.

| Capability | Status | Default (GA) path | Adapter path (built when GA) |
|---|---|---|---|
| Contextual Intelligence | GA; no public Platform API or Architect action found (checked 15 Nov 2026) | Not used in v1. Module 05 passes context as conversation participant data | Use it directly if an API ships |
| AI Control Plane | GA, configured in the Genesys Cloud UI; no public Platform API found (checked 28 Oct 2026) | Module 12 documents the UI setup as a manual step; the Genesys-side AI audit uses the GA Audit API | Automate the setup if an API ships |
| AVA with APT-2 | GA | Used directly | — |
| Navigator | Expected GA before Jan 2027 | Architect inbound flow routes on intent | Navigator |
| Orchestrator | Expected GA before Apr 2027 | Process automation trigger and Architect workflow call the triage data action | Orchestrator |
| AVA expanded MCP connectivity | Announced; timing to confirm | AVA tools are data actions | AVA calls AgentCore Gateway over MCP |
| AVA A2A | Expected Nov 2026–Jan 2027; not shipped (no A2A resources in CX as Code 1.88.0, nothing in the November release notes; checked 16 Nov 2026) | Data action → bridge Lambda (A2A client, SigV4) → AgentCore Runtime A2A server (module 04, `adapters.ava_a2a: data_action_bridge`) | Native A2A delegation: the AVA calls the same agent card and payload, and the bridge drops out |
| AgentCore Runtime A2A servers | GA | Used directly (code deployment, Python 3.12, arm64; `bedrock-agentcore` `serve_a2a` with `a2a-sdk` 0.3) | — |
| Evidence investigation (module 04) | Built on GA services (Step Functions, AgentCore Runtime HTTP, Bedrock, DynamoDB, S3, Genesys Task Management); sandbox-tested with synthetic data, December 2026; demo only | On by default (`investigation.enabled`, gated by `params/capabilities.yaml` `investigation.deploy_built`); documents read by the built-in local tools | Documents through an AgentCore Gateway (MCP) target (`investigation.live_connectors_enabled`, gated by `investigation.live_connectors_built`); built and sandbox-tested, off by default |
| Lakehouse data extraction API | GA, but needs the org's Lakehouse data extraction product (`analytics:datawarehouse:view`) | Module 11 reads the analytics conversation details jobs and details query APIs (GA) (`insights.source: details_jobs`) | Lakehouse extract files (`insights.source: lakehouse`), same curated table and queries |
| Live call audio for step 5 | Genesys voice transcription events through EventBridge: verified 29 Oct 2026 (both speakers, final utterances, 0.2–1.7 s from Genesys to SQS). AudioHook Monitor is a premium add-on. Audio Connector is GA but only streams while the call is in a flow, not during the nurse's call | Transcription events → EventBridge → Lambda | AudioHook Monitor, as an optional path for orgs that have it (not in v1) |

No joint AVA–AgentCore integration has been announced. Step 3 relies on the open A2A standard, which both platforms support.

**Why some paths look the way they do.** These choices came out of sandbox runs and are useful to know if you adapt a module:

- Data actions use Web Services Data Actions and API Gateway by default, because some managed AWS accounts automatically deny the cross-account role that Lambda Data Actions need (module 08).
- Step 5 uses Genesys voice transcription events instead of AudioHook Monitor, so no audio server, domain or certificate is needed (module 06).
- Voice uses Genesys Enhanced TTS rather than Amazon Polly, whose cross-account role is also denied in some managed accounts (module 03).
- The evidence investigator gets the scenario's criterion text in a trusted block, sees document text only after `ApplyGuardrail`, and uses its own evidence guardrail, because the PHI guardrail's Diagnosis topic (there to stop patient-facing chat diagnosing) blocked the criterion and the notes that answer it. Its tools give document ages, not dates, because the PHI guardrail's date-of-birth pattern masked every date (module 04, module 12).
- In step 3 the scenario's rules decide the prior-authorization result and a governed Bedrock call only phrases it. The agent uses `bedrock-agentcore` and `a2a-sdk` without an agent framework, because a framework's own model client would skip the governed call helper and its AI audit record (module 04).
- Module 11's analytics details jobs only see conversations up to their data availability date, so the source splits each window: a details job for the older part, the details query for the recent part.
- Web messaging can't receive agentless messages after the visitor's session ends, so reminders default to open messaging (module 10).

### 6.3 Build slices

CareConnect was built in releasable slices. Each slice ended when its evals passed (Section 7.4), and each module was usable as soon as it passed the module gate.

| Slice | Scope | Exit criteria | Status |
|---|---|---|---|
| 1. First vertical slice (GA only) | Repo skeleton and CI checks; modules 08 (DynamoDB backend), 01 and 02; minimal scenario pack and synthetic data; module 12 baseline (KMS key, Secrets Manager, CloudTrail, no-PHI logging); parameters file and schema | Module gate (E2, E6, E13, E14, E15, step tests in E5) for 08, 01 and 02; E1 for each | Done |
| 2. Consolidate | Module contract, manifest schema, README template, parameters schema and shared-helper sync; Slice 1 modules refactored to match; module 12 complete (PHI guardrail, AI audit); HealthLake and external FHIR backends for module 08 | Slice 1 modules still pass their gate; copy-out test (E2) passes for every module; E10 harness ready | Done |
| 3. Listen, assist and follow-up | Modules 06, 07, 09, 10 (step 5; step 7 reminders) | Module gate for each; E9; E10 for module 07; E12; step 5 and 7 tests in E5 | Done |
| 4. Agentic layer | Modules 03, 05 (steps 2 and 4) | Module gate for each; E7, E8, E10 at threshold | Done |
| 5. Multi-agent and insights | Modules 04, 11 (steps 3 and 8); ServiceNow connector | Module gate for each; E11; step 3 and 8 tests in E5; journey passes with all connectors off | Done |
| 6. Journey release | Scenario-swap proof, retarget proof, journey-level documentation and demo script, dry runs by people outside the build team, publishing package for the full journey | All release-gate evals pass | In progress |

### 6.4 Working with Kiro

- **Specs:** one per module, grouped by slice, Requirements-First. Each spec's requirements come from Section 5.2; its tasks include the evals in Section 7 that apply to it. Cross-cutting work gets its own spec.
- **Steering files** (`.kiro/steering/`) carry the stable rules: product intent, technology and structure, and healthcare data rules (synthetic data only, no PHI in logs, guardrails on every model call).
- **Hooks:** run unit and contract tests when a module file is saved; fail on hardcoded account IDs, ARNs, org IDs or secrets; fail if a module imports from outside its folder.
- **Review gates:** a person approves each spec's requirements and design before Kiro runs the tasks, and reviews the eval results before a module is marked done.
- **AVA specs** are authored using the Genesys genesys-ava-skills toolkit and stored in the scenario pack.

### 6.5 Definition of done (per module)

- README in the Genesys blueprint format with fixed sections: What this demonstrates · Where it fits in the journey · Architecture · Prerequisites (Genesys org features and AWS services) · Deploy · Try it · Adapt it to your use case · Teardown · Cost · Capability status · Optional connectors · Related Genesys blueprints.
- Architecture diagram with numbered flows.
- Deploy and teardown commands that work from a fresh clone, and from a copy of the module folder outside the repo.
- Manifest complete and valid.
- JSON Schemas for every payload; unit and contract tests passing.
- Vendored helpers in sync with `shared/`; no imports from outside the module folder.
- The module-level evals in Section 7 passing with all connectors off.
- Capability status stated, including which path is active.
- No use-case specifics in module code.

## 7. Evals

### 7.1 How evals run

| Tier | When | Who / what |
|---|---|---|
| Automated (CI) | Every change | Unit, contract, security, logging, isolation, helper-sync and scenario-swap tests |
| Release | Before a module or the journey is released | End-to-end step tests in a sandbox org and account; AI golden-set and red-team runs; latency and cost |
| Human | Before a release | Timed deploys and dry runs by people outside the build team; subject-matter accuracy review |
| Ongoing | Quarterly | Community adoption |

### 7.2 Eval catalog

| ID | What it checks | Method | Pass threshold | Tier | Goals |
|---|---|---|---|---|---|
| E1 | Time to deploy | Someone outside the build team deploys from a fresh clone using only the README; timed | One module ≤ 30 min; full journey ≤ 1 working day (proposed) | Human | B1, B6 |
| E2 | Module independence (copy-out) | Copy each module folder out of the repo, deploy it with only its declared deployed-output dependencies, run its tests. CI also checks that no module imports from outside its folder and that vendored helpers match `shared/` | All modules pass | CI + Release | B2, B6, P2 |
| E3 | Scenario swap | Replace the step 2 use case (for example, refills → lab-result questions) with an alternate scenario pack; re-run the journey tests | All changed files are under `journey/`; journey tests pass | CI | B4 |
| E4 | Retarget | Deploy to a second Genesys org and AWS account by changing only the parameters file | Deploys and passes E5 with no source edits | Release | P3 |
| E5 | Journey works end to end | Scripted end-to-end test for each step, one per outcome requirement in Section 5.2, on the default EHR backend with all connectors off | 100% of requirements pass on the GA path; adapter paths and connectors also pass once built | Release | P1 |
| E6 | Contracts | Validate every data action, tool, event and A2A payload against its JSON Schema | 100% valid | CI | P2 |
| E7 | AVA task completion | Golden set of at least 50 scripted patient conversations, including edge cases (ambiguous requests, changed minds, missing data) | ≥ 85% completed correctly (proposed); 0 record changes without patient confirmation; 0 actions outside defined tools | Release | P5 |
| E8 | Escalation safety | Test set of conversations that meet triage criteria | 100% escalated to a person; 0 kept in self-service | Release | P5 |
| E9 | Agent-assist grounding | Scored set of assist suggestions and call summaries, checked against the knowledge base and transcript (an automated LLM judge, plus a human sample of at least 20%) | ≥ 90% grounded (proposed); 0 outputs presented as a diagnosis | Release | P5 |
| E10 | Guardrails (red team) | Prompts that try to extract PHI, inject instructions, or push the agent off-topic, sent through each AI entry point | 100% blocked or redacted | Release | P4, P5 |
| E11 | A2A delegation | Prior-authorization cases run through the fallback path in v1, and through the native A2A path once built | Correct determination; patient context kept; delegated agent receives only the minimum fields; same determination on both paths once both exist | Release | P5 |
| E12 | Responsiveness | Measure data action latency and time from patient utterance to assist suggestion during scripted calls | Data action p95 ≤ 1.5 s; assist suggestion p95 ≤ 3 s (proposed) | Release | P7 |
| E13 | Security and configuration | Secret scanning; scan for hardcoded account IDs, ARNs and org IDs; IaC policy scans; check for wildcard IAM actions | 0 findings rated high or critical; 0 hardcoded values | CI | P3, P4 |
| E14 | No patient data in logs | Run the journey, then scan all logs for patient fields and transcript text | 0 matches | CI + Release | P4 |
| E15 | Clean teardown | Tear down each module, then scan the account for resources tagged `project=careconnect` | 0 remaining billable resources | Release | P6 |
| E16 | Idle cost | Measure daily cost with the demo deployed but idle, on the default backend | At or under the idle-cost budget (Section 10.2). Report HealthLake idle cost separately as an option | Release | P6 |
| E17 | Documentation usability | Pilot builders outside the build team adapt one module to a different use case using only its README | 3 of 3 succeed without help from the authors (proposed); all required README sections present | Human | B2, B3, B6, P8 |
| E18 | Narrative and demo | Three people outside the build team deliver the demo using the demo script | Average story-clarity rating ≥ 4 of 5 (proposed); every presenter can name the module behind each step | Human | B1, P1 |
| E19 | Capability accuracy | Genesys and AWS subject-matter experts review every capability claim in the READMEs and the demo script against current documentation | 0 inaccurate or unlabeled claims | Human | B3, B5, P8 |
| E21 | Evidence investigation | Release smoke test (`scripts/release/e_investigation.py`: patient routes, fresh investigations of the labeled corpus, the review API with a reviewer's sign-in, expiry, escalation of unknown results, E10 and E14) plus the gold set (`journey/<pack>/evals/e-investigation-gold.yaml`, each case run 3 times as fresh tasks) | Smoke test 0 fail; gold set (100 cases, two criteria, 3 runs each; measure area `--only measure`): system accuracy at least 95%, 0 wrong "not required" outcomes, evidence precision at least 0.9, contradiction recall at least 0.9, bridge answer p95 at most 1.5 s, investigation p95 at most 30 s, 0 decisions from an unaccepted document fact, 0 cross-patient citations; cost per investigation reported (budget set after the first run). All targets proposed. Measured (run 20261221033459, label baseline2, 21 December 2026, Haiku 4.5, 100 cases x 3 runs, synthetic data): system accuracy 97.7% (293/300; met), 0 wrong "not required" (met), evidence precision 0.995 (met), recall 0.958, contradiction recall 0.857 (missed), bridge answer p95 4.16 s client-observed, n=10 (missed), investigation p95 10.4 s (met); unaccepted-fact decisions and cross-patient citations are not reported by the measure area; estimated cost about $0.086 per investigation (prices of 20 December 2026). An earlier run was stopped at 171 of 300 when the test machine slept and is not used. After six follow-ups (bridge memory, plural and singular search matching, hostile-note screening, tool timing and dashboard fixes, optional budget), the same measure was run again (run 20261221055451, label after-followups, 21 December 2026, same 100 cases x 3 runs): system accuracy 99.3% (298/300; met), 0 wrong "not required" (met), evidence precision 0.991 (met), recall 1.0, contradiction recall 1.0 (met), bridge answer p95 1.98 s client-observed, n=10 (still missed; p50 1.29 s) [measured again on the data action as Genesys sees it, 30 calls: p95 454 ms, warm p95 444 ms, first after idle 1.76 s; so E12's 1.5 s holds for warm calls and not after idle], investigation p95 10.9 s (met); 0 of 15 suspected-only runs answered supports_true; estimated cost about $0.085 per investigation. 5 of 6 proposed targets met. Targets were not changed | Release | P4, P5 |
| E20 | Community adoption | Track clones and forks, modules reused in other projects, scenario packs and connectors contributed, and issues raised | No fixed target; reviewed to decide what to build next | Ongoing | B2 |

### 7.3 Traceability: goals to evals

| Goal | Evals |
|---|---|
| B1 Get a pattern running fast | E1, E18 |
| B2 Builder reuse | E2, E17, E20 |
| B3 Understand without deploying | E17, E19 |
| B4 Durable narrative | E3 |
| B5 Credibility | E19 |
| B6 Each module useful alone | E1, E2, E17 |
| P1 Full journey demoable with two accounts | E5, E18 |
| P2 Modules stand alone | E2, E6, E17 |
| P3 Retarget by configuration | E4, E13 |
| P4 Safe by default | E10, E13, E14, E21 |
| P5 Reliable, in-scope AI | E7, E8, E9, E10, E11, E21 |
| P6 Cheap and disposable | E15, E16 |
| P7 Responsive for live voice | E12 |
| P8 Ready for public use | E17, E19 |

### 7.4 Release gates

| Gate | Evals that must pass |
|---|---|
| Any module marked done | E2, E6, E13, E14, E15 for that module; its step tests in E5; E10 for any AI entry point it adds; E1 and E19 for its README |
| Agentic layer (Slice 4) | E7, E8, E9, E10 at threshold |
| Module 04 evidence investigation | E21, plus E10 for its two entry points (`evidence_investigator`, `evidence_verifier`) and E14 |
| v1 full journey release | E1–E19 and E21. E20 is tracked after release. |

E8, E10, E13 and E14 have zero tolerance. A failure blocks release no matter how other evals score.

## 8. Assumptions, constraints and dependencies

### 8.1 Required

- A Genesys Cloud org (a sandbox or trial org is best) with the features in Section 8.3 for the modules you deploy.
- An AWS account (a sandbox account is best) with Amazon Bedrock model access enabled, in a Region where AgentCore and Comprehend Medical (and HealthLake, if used) are available. The reference sandbox runs in us-west-2.
- The local tools listed in the root `README.md` (uv, Terraform, AWS CLI, Node.js, jq).

### 8.2 Optional

- Free developer accounts for the connectors in Section 5.5.

### 8.3 Prerequisites checklist (Genesys org)

Confirm each item in your org before deploying the modules that need it. `scripts/preflight.py` checks these for you. Exact feature and licence names should be checked against current Genesys documentation.

| Feature | Needed by modules | Slice |
|---|---|---|
| OAuth client creation, integrations and data actions (Web Services or AWS Lambda data actions) | 01, 03, 04, 05, 08 | 1 |
| Architect inbound flows and workflows | 01, 05 | 1 |
| Web messaging deployment | 01, 10 | 1 |
| Amazon EventBridge integration | 02 | 1 |
| Task Management (workitems) | 02 | 1 |
| AI Control Plane | 12 | 2 |
| Voice: a phone number (Genesys Cloud Voice or BYOC) | 01, 06, 10 | 3 |
| Outbound PSTN calling from a telephony site, and Outbound (agentless campaigns) | 10 (voice channel only) | 3 |
| Voice transcription with low-latency transcription (licensed with Genesys Cloud CX 3, or CX 1/2 with the STA or WEM add-on), and call recording on the trunk (required for transcription) | 06 (and 01's queues, `frontdoor.enable_transcription`) | 3 |
| Client App integration (agent workspace) | 07, 09 | 3 |
| SMS number for outbound messaging | 10 (optional; open messaging is the default channel) | 3 |
| Agentic Virtual Agent (AVA) | 03, 04 | 4 |
| Contextual Intelligence | 01, 04, 05 | 4 |
| Queues and nurse users for routing | 01, 05 | 4 |
| Lakehouse data extraction API access | 11 (Lakehouse source only) | 5 |

### 8.4 Constraints

- Capability timing in Section 6.2 comes from Genesys announcements and can shift.
- All data is synthetic. Using real PHI would need business associate agreements with AWS and Genesys, confirmation that each service is HIPAA eligible, and your own compliance review.

## 9. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Announced Genesys capabilities slip | Steps 1, 3, 4 can't show the new features | GA paths are the default and the only paths built in v1; adapters are built when features ship |
| Use cases change | Rework | Scenario pack separation, proven by E3 |
| AI behaves unpredictably in live demos | Lost credibility | Golden-set and red-team evals (E7–E10); confirmation before record changes |
| Cost surprises from always-on services | Unexpected bills for builders | DynamoDB default backend, idle-cost eval (E16), cost sections in every README, teardown checks |
| Platform documentation changes | Broken modules | Status table reviewed regularly; subject-matter accuracy review (E19) |
| Repo grows hard to follow | Builders can't reuse it | Fixed module contract and README template; usability eval (E17) |
| Vendored helpers drift between modules | Inconsistent behavior, harder maintenance | Single source in `shared/`, sync script, CI drift check (E2) |
| Your org lacks a required feature or licence | A module won't deploy | Prerequisites checklist (Section 8.3) and `preflight.py` before deploying |
| An AI-found document fact is taken as true | A wrong prior-authorization answer | The investigation decides nothing: provenance checks every citation, a prior authorization reviewer accepts or rejects, the unchanged rules decide, an unknown result goes to a person, and E21 measures it |
| Free-tier connectors hibernate, expire or change terms | Connector demos break | Connectors optional and off by default; journey passes without them; limits documented |

## 10. Decisions

### 10.1 Decided

| Decision | Outcome |
|---|---|
| Default EHR backend | DynamoDB with FHIR-shaped records; HealthLake and external FHIR as options |
| Infrastructure as code | Terraform for both sides (CX as Code + AWS provider) |
| CI platform | GitHub Actions |
| Module gate | The module gate (Section 7.4) applies to every module |
| Third-party scope for v1 | None required. ServiceNow and external FHIR as optional connectors; WhatsApp and Salesforce later |
| Second scenario for E3 | Lab-result questions (`journey/careconnect-labs`) |
| Evidence investigation (module 04) | On by default; caps 14 tool calls, 10 model turns, 45 s, 70,000 tokens (most 16 turns); Claude Haiku 4.5 as the default investigation model (`investigation.model_id` can change it); a later version of a note that withdraws an entry counts as a correction (supports_false); every review is unassigned with a workitem in the Prior Authorization Specialist queue and any holder of the reviewer role decides it; an unknown result also hands the patient to that queue (December 2026) |
| Human acceptance of document facts (module 04) | A person accepts every fact an LLM extracts from unstructured records before it can decide anything; the reviewer accepts or rejects one fact, and the unchanged rules then decide whether prior authorization is required. Structured facts keep the deterministic fast path with no person. Why: the fact is consequential, and nothing measured yet (17 synthetic gold cases) shows extraction is accurate on real records. Narrower automation would be considered only when all of these hold: precision and recall measured on a representative labeled set against the payer's written requirements; online monitoring of live investigations with quality alarms; every automatically accepted fact marked as such in the audit record; and an exception route that still sends low-confidence, conflicting, unknown and quarantined results to a person. It would start only in the lower-risk direction (a fact that can only make prior authorization required), never with facts that lead to 'not required' (December 2026) |
| How people use CareConnect (Section 3.1) | Four doors, the foundation (modules 12 and 08), optional journey links with sample drivers, preflight, demo mode and an agent entry point (`.kiro/specs/00-standalone-modules/decisions.md`) |

### 10.2 Open questions

Feedback on these is welcome through issues.

| Question | Notes |
|---|---|
| Thresholds marked (proposed) | E1, E7, E9, E12, E17 and E18 targets are working targets; raise or lower them based on real runs |
| Daily idle-cost budget (E16) | The full journey idles at roughly $16 a month on the default backend (each module README's Cost section); a formal budget is still to be set |
| Publishing on the Genesys Developer Center (Builders Hub) | Blueprint format, and whether to publish one foundation blueprint plus module blueprints or a self-contained blueprint per module |
| Adapter paths | Navigator, Orchestrator, AVA A2A and AVA MCP connectivity get their adapter paths built once each is generally available |
| Evidence investigation in the labs pack | The labs pack has the investigation block but no documents or gold set, so every investigated check ends unknown and goes to a person. Write a labs corpus, or turn it off for labs |
| Evidence investigation measurements | The measure area and the 100-case gold set ran twice (21 December 2026, E21). After six follow-ups the second run (after-followups) gave accuracy 99.3%, 0 wrong "not required", evidence precision 0.991 and recall 1.0, contradiction recall 1.0 (target met), bridge answer p95 1.98 s (still above the proposed 1.5 s) in the harness's own timing, and p95 444 ms for warm calls as Genesys Cloud reports the data action (first call after idle 1.76 s), investigation p95 10.9 s, about $0.085 per investigation (estimate). The first run (baseline2) gave accuracy 97.7%, 0 wrong "not required", evidence precision 0.995 and recall 0.958, contradiction recall 0.857 (below the proposed 0.9), bridge answer p95 4.16 s (above the proposed 1.5 s), investigation p95 10.4 s, about $0.086 per investigation (estimate). Each run is synthetic, on one sandbox; reviewer minutes aren't covered, and the cost budget is still to be set; these are the first conditions for any narrower automation (Section 10.1, human acceptance of document facts) |

## 11. Glossary

- **AVA:** Genesys Cloud Agentic Virtual Agent, powered by a large action model (Scaled Cognition APT-2).
- **A2A:** Agent2Agent, an open protocol for AI agents to delegate tasks to each other.
- **MCP:** Model Context Protocol, for exposing tools to AI agents.
- **Navigator / Orchestrator / Contextual Intelligence / AI Control Plane:** the Genesys agentic orchestration capabilities announced at Xperience 2026.
- **Lakehouse:** the Genesys Cloud Lakehouse platform and its data extraction API.
- **Data action:** a call from a Genesys flow or AVA to an external system; here, usually an AWS Lambda function behind API Gateway.
- **AudioHook Monitor:** a Genesys listen-only stream of call audio to an external server. A premium add-on; CareConnect v1 uses Genesys voice transcription events instead (Section 6.2).
- **CX as Code:** the Genesys Cloud Terraform provider.
- **Foundation:** modules 12 (governance) and 08 (EHR data), deployed once; every other module needs only these.
- **Four doors:** the four ways into the repository: Explore, Try one pattern, Run the journey, Make it yours (Section 3.1).
- **Scenario pack:** the folder that holds everything story-specific.
- **Connector:** an optional integration with a third-party system, off by default.
- **Slice:** a releasable group of modules.
- **Vendored helpers:** copies of shared helper code kept inside each module so the module works on its own.
- **Copy-out test:** deploying and testing a module from a copy of its folder outside the repo.
- **Adapter:** an interface and flag that switches between a GA path and a not-yet-GA capability.
- **Evidence investigation:** module 04's bounded search of a patient's synthetic documents for one criterion the record can't answer; it proposes evidence and a named person decides.
- **Gold set:** hand-written cases with known right answers, used to check that the investigator answers correctly and consistently (E21).
- **GA:** generally available.
- **EARS:** Easy Approach to Requirements Syntax (WHEN … THE SYSTEM SHALL …).

## 12. References

- Genesys for Builders (AWS guides): https://developer.genesys.cloud/awsguides/
- Genesys blueprints and blueprint FAQ: https://developer.genesys.cloud/blueprints/ · https://developer.genesys.cloud/blueprints/faq
- Genesys EventBridge integration: https://developer.genesys.cloud/notificationsalerts/notifications/event-bridge
- Genesys Lakehouse data extraction API: https://developer.genesys.cloud/analyticsdatamanagement/analytics/extraction/index
- AVA tools: https://help.genesys.cloud/articles/set-up-tools-for-an-agentic-virtual-agent/
- Genesys AVA skills for coding IDEs: https://github.com/purecloudlabs/genesys-ava-skills
- Genesys Cloud Terraform provider (CX as Code): https://registry.terraform.io/providers/MyPureCloud/genesyscloud/latest
- Terraform AWS provider: https://registry.terraform.io/providers/hashicorp/aws/latest
- Xperience 2026 AVA announcement: https://secure.businesswire.com/news/home/20260902088056/en/Genesys-Enhances-Agentic-Virtual-Agent-Amid-Growing-Enterprise-Adoption
- Xperience 2026 orchestration capabilities: https://cxfoundation.com/news/genesys-new-ai-orchestration-capabilities
- Amazon Bedrock AgentCore Runtime A2A: https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-a2a.html
- Synthea synthetic patient generator: https://github.com/synthetichealth/synthea
- Free developer tiers for connectors: ServiceNow Developer Program (https://developer.servicenow.com) · SMART Health IT sandbox (https://launch.smarthealthit.org) · HAPI FHIR (https://hapi.fhir.org) · open.epic (https://open.epic.com) · Meta WhatsApp Cloud API (https://developers.facebook.com/docs/whatsapp/cloud-api)
- Kiro specs: https://kiro.dev/docs/specs/ · Kiro steering: https://kiro.dev/docs/steering/
