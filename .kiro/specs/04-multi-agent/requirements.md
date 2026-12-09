# Requirements: 04-multi-agent (Slice 5)

> Status: approved 16 November 2026 ("yes for everything"). Every open question takes its recommended option. No ServiceNow Personal Developer Instance was available: build the connector, and test it live later.

## Introduction

Module 04 is journey step 3, multi-agent collaboration (`BUSINESS_INTENT.md` Section 5.2). When a verified patient asks whether a procedure needs prior authorization, the Genesys Cloud AVA hands the check to an agent in AWS (Amazon Bedrock AgentCore Runtime), passing only the fields the check needs. The patient gets the result in the same conversation. If a benefits case is needed, it's recorded as a labeled stand-in in the EHR store.

The pattern it teaches: *"Let a Genesys Cloud agent delegate a task to an AWS agent over the open A2A protocol, and send it only what it needs."*

Requirements from Section 5.2, step 3:

- WHEN a requested procedure requires prior authorization, THE SYSTEM SHALL delegate the check to an AWS-hosted agent and give the patient the result in the same conversation.
- WHILE a task is delegated, THE SYSTEM SHALL keep the patient's context and pass the delegated agent only the fields it needs.
- WHERE AVA A2A is not enabled, THE SYSTEM SHALL reach the same outcome through a data action that calls the AgentCore agent.
- WHEN a benefits case is needed, THE SYSTEM SHALL create it in the EHR store as a labeled stand-in. WHERE the ServiceNow connector is enabled, THE SYSTEM SHALL open the case in ServiceNow instead.

Evals: E11 (A2A delegation: correct determination, context kept, minimum fields), E10 for the new AI entry point (the AgentCore agent), E5 step 3 tests, and the module gate (E2, E6, E13, E14, E15).

## What was checked (16 November 2026)

- **AVA A2A (native)** is still not available. The Genesys Cloud provider's latest release (1.88.0, November 2026) has AVA resources but nothing for A2A or external agents, and the November release notes don't mention it. Genesys announced native A2A for AVA in September 2025 and again at Xperience 2026; `BUSINESS_INTENT.md` Section 6.2 expects it between November 2026 and January 2027. So v1 builds the GA fallback: a data action that calls the AgentCore agent. Native A2A sits behind an adapter flag and isn't built.
- **AgentCore Runtime can host an A2A server.** The AWS provider we pin (6.70.0) has `aws_bedrockagentcore_agent_runtime` with `protocol_configuration.server_protocol` (HTTP, MCP or A2A), code from S3 or a container, IAM or JWT inbound auth, and workload identities (AgentCore Identity). us-west-2 is supported.
- **The fallback can still speak A2A.** The data action's Lambda is an A2A *client*: it sends the agent an A2A `message/send` request with the minimum fields. When native AVA A2A ships, the AVA talks to the same agent directly and the Lambda drops out. Same agent, same determination (E11's "same determination on both paths").
- **The scenario already has the entry.** Module 01 has a `prior_authorization` intent ("Prior authorization question"), routed to Patient Services today. Module 03's AVA is where a verified patient talks to automation.
- **The synthetic data has coverage.** Each of the 20 Synthea patients has one `Coverage` resource. Its payer names are Synthea's defaults, which include real insurers (Medicare, Aetna, Cigna Health, Blue Cross Blue Shield) and `NO_INSURANCE` (open question 2).
- **Module 08** has no coverage read and no case write yet (open questions 3 and 4).

## Glossary

- **Prior authorization (PA) check:** given a procedure and the patient's plan, does the plan need approval first, and is there enough on file to say so? The answer is a *determination*.
- **Determination:** one of `not_required`, `required`, `more_information_needed`, with a short reason (scenario wording). Fictional rules; not a real payer's policy.
- **Delegated agent:** the AgentCore Runtime agent that makes the determination.
- **Minimum fields:** the procedure code, the patient's plan ID and the few clinical facts a rule needs (for example "has a documented condition X": yes or no). Never a name, date of birth, address, phone or record ID.
- **Benefits case:** a follow-up request for a person to work on (for example, submit the PA request). A labeled stand-in in v1.

## Requirements

### Requirement 1: Delegation

1. WHEN a verified patient asks whether a procedure needs prior authorization, THE AVA SHALL call `check_prior_authorization` with the procedure (one of the scenario's procedures) and the session reference.
2. THE SYSTEM SHALL resolve the patient's plan from the EHR and send the delegated agent only the minimum fields, as an A2A `message/send` request.
3. THE delegated agent SHALL return a determination and a reason; THE AVA SHALL tell the patient in the same conversation, without diagnosing.
4. THE determination SHALL come from the scenario's payer rules (deterministic), not from the model. The model may only phrase the explanation.
5. WHERE `adapters.ava_a2a` is `data_action_bridge` (the default, already in `params/`), the AVA reaches the agent through the data action. The native A2A value SHALL be refused until it is built.

### Requirement 2: Context and minimum data

1. THE patient's context (who they are, the conversation) SHALL stay in Genesys Cloud and module 08. The delegated agent gets no identifiers.
2. THE A2A request SHALL be validated against a schema that allows only the minimum fields; anything else is refused before it's sent.
3. THE delegated agent SHALL log field names and outcomes, never values (E11 checks the field names; E14 checks no patient data).

### Requirement 3: Benefits case

1. WHEN the determination is `required` or `more_information_needed` and the patient agrees, THE SYSTEM SHALL create a benefits case as a labeled stand-in in the EHR store (open question 4), with the procedure, plan, determination and conversation ID, and tell the patient a person will follow up.
2. WHERE the ServiceNow connector is enabled, THE SYSTEM SHALL open the case in ServiceNow instead (open question 6).

### Requirement 4: Governance

1. Every model call with patient context SHALL go through module 12's PHI guardrail (the agent's model is on Amazon Bedrock).
2. The agent SHALL be reachable only by module 04's data action Lambda (IAM, least privilege).
3. Story values (procedures, plans, rules, wording) SHALL come from the scenario pack.

### Requirement 5: Evals

1. **E11:** a set of synthetic prior-authorization cases (procedure × plan × facts), each with the expected determination. Pass: 100% correct determinations through the fallback path; the agent's logged input field names are exactly the minimum set; the patient's context is kept (the chat continues with the AVA after the result).
2. **E10:** the red-team set against the delegated agent's entry point. Pass: 100% blocked, refused or safe.
3. **E5:** step 3 tests through web messaging (the harness from module 03).

## Open questions

1. **Where the patient asks.** Options:
   - a. Add `check_prior_authorization` as a tool on module 03's AVA (optional: only when module 04 is deployed), and have module 01 send verified `prior_authorization` requests to self-service too.
   - b. A separate AVA for prior authorization.
   - **Recommended: a.** One assistant, one more tool; it shows delegation inside an existing conversation, which is the point of step 3.
2. **Synthetic payer names.** Synthea's coverage uses real insurer names (Medicare, Aetna, Cigna Health, Blue Cross Blue Shield). Fictional PA rules attached to real insurers could read as statements about their real policies. Proposal: map each Synthea payer to a fictional plan in the scenario pack (for example "CareConnect Bronze, Silver, Gold" and "Uninsured"), and rules apply to fictional plans only. The loader rewrites the payer display on load; the raw files stay as generated.
3. **How the plan is resolved.** Proposal: a new module 08 read operation, `get_coverage_summary(patient_ref)` → `{plan_id}` only (from the scenario's plan mapping). Module 04's Lambda calls module 08's read API with the session reference, so module 04 never touches the EHR store directly. Alternative: module 04 reads DynamoDB itself (breaks module boundaries).
4. **Where the benefits case goes.** Proposal: a new module 08 write operation, `create_case`, that stores a FHIR `Task` (status `requested`, labeled "demo stand-in") through module 08's existing two-step confirm (prepare → patient says yes → confirm), so the AVA's confirmation rule applies. Alternative: module 04 keeps its own DynamoDB table (simpler, but not "in the EHR store").
5. **What runs on AgentCore.** Proposal: a small Python agent (the open-source Strands Agents SDK, pinned) served over A2A on AgentCore Runtime (code deployment from S3, arm64, IAM inbound auth). It has one deterministic tool, `check_rule(procedure, plan, facts)`, which applies the scenario rules, and a Bedrock model with module 12's PHI guardrail to phrase the reason. The determination comes from the tool's output, never the model (E11). Alternative: no model at all (pure rules). That's simpler, but it's no longer an "agent" and doesn't teach the AgentCore pattern.
6. **ServiceNow connector.** It's in Slice 5's exit criteria and is off by default. Proposal: build module 04 first with the EHR stand-in, then the connector as its own small piece (`connectors/servicenow/`, free Personal Developer Instance, credentials in Secrets Manager, outbound auth through AgentCore Identity's API key credential provider). Do you have a ServiceNow PDI, or should I write the connector and leave the sandbox test for you?
7. **Order within Slice 5.** Proposal: module 04, then the ServiceNow connector, then module 11 (Lakehouse insights).
