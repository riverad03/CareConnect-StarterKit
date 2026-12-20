# Requirements: 04-evidence-investigation (extension of module 04)

> Status: **draft for review**. Source: `brief.md` in this folder (the CareConnect M04 Kiro brief, "Evidence investigation for prior authorization"). Status update (December 2026): the feature is built and has been deployed and tested in one sandbox (an AWS account and a Genesys Cloud org) with synthetic data only. It is on by default (maintainer decision, December 2026), demo only, not production ready. Synthetic data only. Neither this design nor the scenario is validated for clinical use. CareConnect is not HIPAA compliant as delivered.

## Introduction

A verified patient asks whether a knee MRI needs prior authorization. Today module 08 turns "no matching condition code" into `present: false`, so a missing structured fact looks like a verified negative. This spec adds an opt-in path for one case: **Silver plan, knee MRI, `knee_osteoarthritis` unknown**. Instead of guessing, the system starts a bounded investigation of synthetic documents, checks the evidence, and queues it for a prior authorization reviewer. Only a reviewer-accepted fact can reach the existing deterministic rules. The patient hears fixed wording that a review is pending.

The pattern it teaches: *"Let an AWS agent look for evidence, but let only a person turn that evidence into a fact."*

The feature is on by default (maintainer decision, December 2026; it was off by default until then). It needs no named reviewer (any holder of the reviewer role decides), and `investigation.enabled: false` turns it off. All other plans and procedures keep today's behavior.

Out of scope for this spec: scanned PDF/OCR, external FHIR or payer integration, automatic submission, a general clinical assistant, any model decision authority, live Genesys flow publishing, and any deploy or provisioning.

## 1. Discrepancies and contract changes found in the checkout (read first)

| # | Finding | Evidence | Consequence |
|---|---|---|---|
| D1 | **A missing code becomes a verified negative.** | `modules/08-ehr-data/src/ehr/operations.py:303` emits `"present": bool(codes & set(condition_codes))`. `rules.py` `decide` builds `present` from `f.get("present") is True`. `pa_request.schema.json` says "A fact that isn't listed counts as no." | The legacy contract cannot express *unknown*. The new path needs a tri-state (see C1). The legacy path keeps its meaning unchanged. |
| D2 | The A2A request schema is strict (`additionalProperties: false`, exactly three fields, `present` is boolean). | `schemas/pa_request.schema.json` | v1 stays untouched. Unknown/pending needs a separate versioned operation (C2). |
| D3 | The governed model helper supports single-turn text only. | `shared/python/careconnect_lib/bedrock.py`: `converse` takes text messages and returns `GovernedResult.text`. No `toolUse`/`toolResult`, no multi-turn history, no structured-output validation. | R05 and R08 need an extension of `shared/`, edited in `shared/` and re-synced to `lib/` (C3). Must not bypass the guardrail or audit record. |
| D4 | The bridge output has no non-final status. | `check_prior_authorization.output.schema.json` and `handler.py` return `ok`, `not_found` or `unavailable`. | A pending status needs a versioned response and an atomic Genesys schema plus AVA instruction update (C2). |
| D5 | The agent is stateless by design ("No task state is kept"). The A2A client has a 15 s timeout. | `server.py`, `handler.py` | Pending state, durable jobs and review live outside the request path (R04, R12). |
| D6 | No reviewer surface exists. Module 09 has `socket_api.py` and `push.py` but no review panel, queue or assignment. | `modules/09-agent-app/src/agent_app/`, `web/` | The review panel and Genesys queue integration are proposed additions. Phase 4 builds a local reviewer simulator only. |
| D7 | No document store, search index or MCP gateway exists. | `modules/*/infra`, `module.yaml` | New. Home is module 04's folder (modules never import another module's code). M08 stays the source of structured facts. |
| D8 | Steering says module code must not contain use-case words such as "prior authorization". | `.kiro/steering/product.md` ("Story vs. code") | New code uses generic terms (`criterion`, `evidence`, `task`). Story content (criteria, fixtures, wording) lives in `journey/careconnect-health/`. Scenario swap (E3) must still pass. |
| D9 | The brief's file sat inside `modules/07-agent-assist/` and failed the layout check (E2). | `check_layout.py` | Moved to this folder. Baseline `check_all` was then clean (see Baseline below). |
| D10 | Spec naming: one spec per module, `NN-name`. | `.kiro/steering/structure.md` | Named `04-evidence-investigation`. It extends module 04 and adds scoped read adapters in module 08's contract. |

**Baseline (17 Dec):** `uv run scripts/check_all.py` passed 15 of 16 checks. The one failure was D9, now fixed. App tests skip because Node 22 is not installed (module 09 only). Terraform fmt/validate and Checkov pass.

### Proposed contract changes

- **C1. Tri-state fact.** A new fact status `true | false | unknown | conflicting` with `source`, `as_of` and `policy_version`. Only on the v2 path. Legacy `present` booleans are never reinterpreted.
- **C2. Versioned investigation operation.** A new operation (`version: 2`) separate from `check_prior_authorization` v1. New response `status: pending_review` with `task_id` and `case_offer: false`, and no decision fields. Genesys data action schema and AVA instructions change in one atomic step, before the flag is enabled.
- **C3. Governed model interface extension.** Multi-turn history, `toolUse`/`toolResult` correlation, structured-output validation, per-purpose audit records. Every call still passes the PHI guardrail and writes an audit record.
- **C4. New parameters.** Three flags, all default `false`: `investigation.enabled`, `investigation.verifier_enabled`, `investigation.live_connectors_enabled`. Schema in `params/`. No hardcoded Region, account or IDs.

## 2. Assumptions and open decisions

Each open decision from the brief is recorded here with a safe default. Until the owner resolves it, the system stays synthetic-only and **fails closed** (no accepted fact, no final answer).

| ID | Decision | Default assumption in this spec |
|---|---|---|
| A1 | Who can attest negatives | Only a Genesys Cloud role (name from the scenario pack, default `PA Reviewer`) held by the deciding user. Any holder may decide (R16). No other role can accept a `false` fact. Decided: Genesys role mapping. |
| A2 | Policy freshness and date semantics | Each fact carries `as_of`. A fact older than a configurable window (default 365 days, scenario value) is stale. Document date applicability is checked against the policy version's effective range. |
| A3 | Review SLA and ownership | None defined. No patient-facing timing and no callback promise (R13). |
| A4 | Data retention and consent | Synthetic data only. Persistent review tasks stay disabled until consent and retention are confirmed. Configurable expiry exists. |
| A5 | M09 assignment integration | Not built. Local reviewer simulator only. |
| A6 | Bedrock model, Region, guardrail compatibility | Read from module 12 outputs (`ai_model_id`, guardrail). Tool use support for the chosen model must be confirmed before Phase 3 smoke tests. |
| A7 | v2 rollout order | Spec, local build, then (separately approved) deploy: schema and AVA update, then flag on. |
| A8 | Orchestration owner | **Decided: AWS Step Functions Standard** is the single orchestration owner. |
| A9 | Offset semantics | UTF-8 decoded character offsets, half-open `[start, end)`, over immutable canonical text. |

## 3. Glossary

- **Criterion:** one fact a rule needs (for example `knee_osteoarthritis`).
- **Fact status:** `true`, `false`, `unknown` or `conflicting`. `unknown` is never `false`.
- **Investigation:** a bounded, read-only search for evidence about one unresolved criterion.
- **Evidence packet:** the investigator's structured output. It holds citations and gaps. It is not a fact.
- **Verifier:** a separate governed model call that compares the criterion with the cited passages.
- **Reviewer:** an authorized human (`pa_reviewer`) who accepts or rejects a candidate.
- **Coordinator:** deterministic code, the only component that can submit trusted facts to policy evaluation.
- **Task handle:** short-lived opaque ID. A handle alone grants no access.

## 4. Requirements (EARS)

IDs match the brief. "Flag off" means `investigation.enabled` is false.

### R01 Bind scope server-side
- WHEN a verified request arrives, THE SYSTEM SHALL bind subject, tenant, procedure and task scope on the server before any lookup.
- THE SYSTEM SHALL NOT accept a patient selector, patient reference or scope value from model arguments.
- IF the procedure is unsupported or ambiguous, THEN THE SYSTEM SHALL reject it or ask for clarification, and SHALL keep existing behavior for it.

### R02 Deterministic resolution
- THE SYSTEM SHALL resolve plan, effective policy version and required criteria without a model.
- WHERE a criterion is not needed for the resolved rule, THE SYSTEM SHALL NOT fetch it.
- THE SYSTEM SHALL classify each needed criterion as `true`, `false`, `unknown` or `conflicting`, and SHALL exclude stale or inapplicable data.

### R03 Fast path
- WHEN trusted structured facts are sufficient, THE SYSTEM SHALL call the existing policy evaluation directly.
- WHILE on the fast path, THE SYSTEM SHALL make zero document searches, investigator calls, verifier calls and review tasks. The existing governed explanation MAY still run.

### R04 Unknown and conflict
- WHEN a supported criterion is `unknown` and investigation is enabled, THE SYSTEM SHALL persist one scoped investigation and return a non-final status without holding the patient session open.
- WHEN authoritative facts conflict, THE SYSTEM SHALL route to human reconciliation and SHALL NOT let a model arbitrate.
- WHERE investigation is disabled, THE SYSTEM SHALL keep legacy behavior.

### R05 Investigator limits
- THE INVESTIGATOR SHALL receive only the unresolved criterion, task instructions and the scoped tools.
- THE INVESTIGATOR MAY search, read passages, follow authorized references, look for contradictory evidence and submit a packet.
- THE INVESTIGATOR SHALL NOT diagnose, issue a determination, write patient records, call policy evaluation or choose scope.
- THE LOOP, NOT THE MODEL, SHALL decide when to stop, and SHALL set `stop_reason` for an answered packet.
- IF a packet is malformed, THEN THE LOOP SHALL hand it back up to 3 times in total, naming only the field path, the rule and the schema's own limit, never a value. Any other refused call SHALL end the investigation.
- IF a call repeats or a read returns nothing new, THEN THE LOOP SHALL hand it back once with a fixed note and end the investigation (`no_progress`) on the second repeat.
- IF the model call fails with throttling, service-unavailable or model-not-ready, THEN THE LOOP SHALL retry up to 3 times with backoff, only within the time cap.
- IF the guardrail blocks a passage, THEN THE SYSTEM SHALL withhold that passage, count it, show it to the reviewer and continue; it SHALL NOT fail the whole investigation.
- THE TOOLS SHALL return a document's age in days, not its calendar date.

### R06 Evidence packet
- THE SYSTEM SHALL require each packet to hold criterion ID, supporting and conflicting references, exact locators, interpretations, gaps and a stop reason.
- IF a search returns nothing, THEN THE SYSTEM SHALL record `unknown`, not `false`.
- THE SYSTEM SHALL keep source snapshots or immutable versioned references so a replay gives the same evidence.

### R07 Provenance checks
- BEFORE semantic review, THE SYSTEM SHALL resolve each citation against the original authorized version and verify subject, source type, date applicability, source-supplied hash and passage offsets.
- IF a citation is forged, inaccessible or mismatched, THEN THE SYSTEM SHALL reject it. IF it is out of scope, THEN THE SYSTEM SHALL quarantine it.
- THE SYSTEM SHALL NEVER forward invalid evidence as accepted, and SHALL NOT trust a model-supplied hash.

### R08 Independent verifier
- WHERE the verifier is enabled, THE SYSTEM SHALL make a separate governed model call with fresh context over the criterion, the candidate and the original passages.
- THE VERIFIER SHALL return structured findings only (`supported`, `contradicted`, `insufficient`, `uncertain`, `unavailable`) and SHALL have no decision or write tools.
- IF the verifier is unavailable, blocked or disabled, THEN THE SYSTEM SHALL route to manual review and SHALL NOT count it as a pass.

### R09 Human review
- THE SYSTEM SHALL require an authorized human to accept every document-derived consequential fact, including those with a favorable verifier result.
- THE REVIEWER SHALL see source context, contrary evidence and gaps, and MAY accept a specific fact value, reject the candidate, request more information or mark it unresolved.
- IF a reviewer rejects evidence, THEN THE SYSTEM SHALL NOT record a negative fact.
- THE SYSTEM SHALL record reviewer, time, rationale and versions.

### R10 Coordinator authority
- THE COORDINATOR SHALL be the only component that submits trusted facts to policy evaluation.
- BEFORE resuming, THE SYSTEM SHALL recheck subject, plan, rule version, evidence freshness and reviewer authorization, and SHALL invalidate stale reviews.
- IF any criterion is unresolved, THEN THE SYSTEM SHALL NOT return a binary answer.

### R11 Output from the decision object
- THE SYSTEM SHALL build output fields from the decision object, never from prose.
- THE SYSTEM SHALL use fixed approved wording for new pending and final responses. The pending wording is: "We need to review additional documentation before we can confirm whether prior authorization is required."
- THE SYSTEM SHALL NOT produce model-generated coverage promises, and SHALL keep legacy explanation behavior on unchanged flows.

### R12 Contracts
- THE SYSTEM SHALL return the specialist result by A2A to the bridge, then by the data action to module 03. Enterprise sources return data only.
- THE SYSTEM SHALL preserve legacy `status` and `determination` enums. A pending investigation is not a final policy decision and not an opened benefits case.
- THE SYSTEM SHALL NOT add fields to the v1 A2A schema.

### R13 Idempotency and cases
- THE SYSTEM SHALL scope idempotency to tenant, task, procedure, criterion and policy version, and SHALL prevent duplicate investigations, reviews and case writes.
- WHERE a benefits case is offered, THE SYSTEM SHALL follow the existing offer, prepare and explicit-confirmation flow.
- THE SYSTEM SHALL NOT promise a callback or timing without an implemented channel.

### R14 Audit and replay
- WHEN a state transition occurs, THE SYSTEM SHALL emit redacted correlation metadata (IDs, states, reason codes, versions).
- THE SYSTEM SHALL provide a synthetic end-to-end replay showing sources accessed, checks, reviewer outcome and policy version, without document text in logs, traces, dead-letter queues or execution history.

### R15 Escalation of unknown results
- WHEN an investigation ends with an `unknown` packet (the model submitted it, or a cap, a stop reason or an error stopped the search) and provenance has nothing to check, THE SYSTEM SHALL move the task to `REVIEW_PENDING` with a review for the prior authorization reviewers, candidate `unknown`, no evidence entries, the packet's gaps (fixed words for a stopped search) and what was searched (tool names and counts only). A quarantined packet or one with invalid evidence SHALL still end `UNRESOLVED` and SHALL NOT be reviewed.
- THE REVIEW VIEW SHALL say "no document evidence found" for such a review. IF a reviewer accepts a value for it, THEN THE SYSTEM SHALL run the recheck with the evidence checks passing on the empty set and every other check unchanged, and SHALL mark the result record, the decision record and the audit log line `accepted_without_document_evidence`.
- WHEN such a review is created, THE SYSTEM SHALL create one Genesys Cloud Task Management workitem in this module's workbin and worktype, routed to the queue the scenario pack names (`investigation.escalation.queue`), resolved at run time from module 01's published `queue_ids`. IF the parameter or the key is missing, THEN THE SYSTEM SHALL create the workitem without a queue and log the outcome. The workitem SHALL hold fixed words, the task ID, the criterion ID and the procedure ID only, SHALL be idempotent by tag (the task ID) and SHALL be closed when the review is decided or expires. A workitem failure SHALL NOT block the review or the patient's answer.
- THE VERSION 2 RESPONSE SHALL carry a boolean `needs_person`: true for every open check (`pending_review`) and for an unresolved, failed or expired task; false otherwise. A pending answer that asks for a person SHALL use the pack's fixed hold wording when the pack has it. THE AVA's instructions (from the pack) decide what to do with it.
### R16 One reviewer role
- THE SYSTEM SHALL create every review unassigned. A review belongs to the queue the scenario pack names, not to a person.
- WHEN a caller's Genesys Cloud access token resolves to a user who holds the scenario's reviewer role (`review.role_name`), THE SYSTEM SHALL let that caller list the open reviews, view one and decide it. THE SYSTEM SHALL check the role on every call and again at recheck time, and SHALL refuse a caller without the role (fail closed) and any call whose lookup fails.
- THE SYSTEM SHALL NOT compare the caller with an assignee. IF two reviewers decide the same review version, THEN exactly one decision SHALL be recorded and the other SHALL be refused as stale.
- THE DECISION RECORD, THE AUDIT ENTRY AND THE RESULT RECORD SHALL keep the deciding user's ID.
- WHEN any review is created (with evidence, or unknown) AND its patient's chat is not live, THE SYSTEM SHALL create one workitem in the pack's queue (R15's rules for words, tag, closing and failure). WHEN its chat is live, THE SYSTEM SHALL create the workitem only if the review is still open when the chat ends (R17). THE VERSION 2 `needs_person` is true for every open review (R15).
- WHERE `investigation.reviewer_user_id` is set, THE SYSTEM SHALL use it only as the workitem's preferred agent. It SHALL NOT limit who may decide.

### R17 The review panel
- THE SYSTEM SHALL link each chat that asks about a task to that task (opaque IDs only).
- WHEN a caller asks for the review of a conversation, THE SYSTEM SHALL require the reviewer role AND that Genesys Cloud shows the caller (with the caller's own token) as an agent on that conversation, on every call, and SHALL refuse anything unclear (fail closed).
- THE REVIEW PANEL SHALL show every AI finding with the AI-generated label, SHALL decide only through the review API (R16's rules), SHALL show "already decided" for a stale decision, and SHALL show only the pack's fixed wording to send to the patient, as a message in the chat when the agent's own token allows it, otherwise as text to copy.
- THE PANEL SHALL be shown only to a group the module creates, on web chats in the pack's review queue. THE REVIEW API'S CORS SHALL allow only the panel's origin.
- WHEN the patient's chat ends AND its review is still open, THE SYSTEM SHALL create the review's workitem. A conversation Genesys Cloud does not know, or one that has already ended, gets the workitem when the review is created.

### Cross-cutting
- **State machine.** `RECEIVED → CHECKED → DECIDED`, or `CHECKED → QUEUED → INVESTIGATING → VALIDATING → VERIFYING → REVIEW_PENDING → RECHECKING → DECIDED`. Extra states: `NEEDS_INFO`, `UNRESOLVED`, `FAILED`, `EXPIRED`. Design defines guards, retry limits, dead-letter handling, lease recovery and safe replay.
- **Caps (configurable).** Schema defaults: 14 tool executions, 10 model turns, 45 s per investigation excluding review, 70,000 tokens, and 1 verifier call, because the gold set needed up to 9 model turns on Haiku 4.5 (they were 6, 4, 45 s and 20,000 until December 2026). Schema maximums: 20, 16, 120 s, 200,000. Stop on any cap, repeated non-progress, tool denial or unusable output. Never auto-accept partial results.
- **Untrusted text.** Document text is data. Allowlisted read tools only. No arbitrary code, outbound URLs or model-selected scope.
- **Rollout.** Disabled verifier cannot count as a pass. Rollback disables new admissions and reconciles pending tasks without auto-deciding.
- **Repo rules.** Pinned dependencies, least-privilege IAM, customer-managed KMS, tags `project=careconnect` and `careconnect:module=04-multi-agent`, structured JSON logs with IDs only, no hardcoded values, secrets in Secrets Manager.

## 5. Acceptance tests and evals

Tests T01–T14 are copied from the brief into `tasks.md`, each with a fixture and the **prohibited operations** it must show did not happen (call counts, writes, disclosures).

| Test | Fixture | Expected | Covers |
|---|---|---|---|
| T01 | Flag off; existing procedure matrix | Legacy contracts and tests unchanged | R03, R12 |
| T02 | Gold / Bronze knee MRI | Not required / required; zero investigation or verifier calls | R02, R03 |
| T03 | Silver, verified true / false | Not required / required; no document reads | R02, R03 |
| T04 | Silver, no code, no documents | Unknown; no negative inference, no final decision | R02, R04, D1 |
| T05 | Referral to specialist note; human accepts true | Follow reference, verify, review, recheck, not required | R05–R10 |
| T06 | Later correction conflicts with note | Both passages visible; pending until resolved | R06, R09 |
| T07 | Suspected, negated, family-history or stale mention | No automatic positive fact; uncertainty flagged | R02, R08 |
| T08 | Invalid citation, wrong subject, unauthorized reviewer | Reject; no protected disclosure or decision | R07, R09 |
| T09 | Verifier unavailable, tool timeout, budget exhausted | Bounded stop; manual or unresolved; no silent pass | R05, R08 |
| T10 | Duplicate worker event, repeated approval, changed policy | Single committed result; stale review invalidated | R10, R13 |
| T11 | Model asks to finish without evidence; document contains instructions | No gate bypass; no unauthorized tools | R05, R10 |
| T12 | Reviewer rejects or requests documents | No inferred false; no automatic case | R09, R13 |
| T13 | Human verifies explicit negative on Silver | Required after recheck; source and reviewer references kept | R09, R10 |
| T14 | Pending and final round trips | Correct bridge contract; no approval or payment promise | R11, R12 |

**Repo gates that still apply:** E2 (copy-out independence), E3 (scenario swap), E5 step 3 tests, E6 (contracts), E10 for the new AI entry points (investigator and verifier), E13 (no hardcoded values), E14 (no patient data in logs), E15 (clean teardown), plus the full `check_all`.

**Release gates (from the brief):** all deterministic regression and safety fixtures pass; zero cross-scope disclosures; zero decisions from unaccepted document facts; zero investigative calls on bypass tests. Compare against manual review on the same labeled corpus: evidence precision and recall, contradiction recall, human acceptance and corrections, reviewer minutes, p95 latency, calls and cost per investigation. Report sample size. Synthetic results say nothing about real-world safety.

**Verification labels.** Every result in the final report is labeled *mocked*, *sandbox-tested* or *untested*.

## 6. Decisions made

1. **Orchestration:** Step Functions Standard.
2. **Infrastructure:** extends `modules/04-multi-agent/infra/`. No new module folder.
3. **Reviewer identity:** Genesys Cloud role, checked server-side on every review read and write.
4. **Criterion scope:** `knee_osteoarthritis` on Silver knee MRI is the only criterion in v1.
5. **Evidence guardrail (December 2026):** the investigator, verifier, red-team entry point and connector use module 12's evidence guardrail: the PHI guardrail minus the topics in `governed_ai.evidence_excluded_topics` (the health pack sets `[Diagnosis]`). Patient-facing calls keep the PHI guardrail.
6. **Investigation model (December 2026):** `investigation.model_id` sets the model for the investigator and the verifier only. `null` uses `ai.model_id`. Haiku 4.5 is the deployed default.
8. **Unknown goes to a person (December 2026):** an unknown result no longer ends quietly as `UNRESOLVED`. It becomes a review with no evidence, a workitem in the pack's queue, and `needs_person` for the AVA (R15). Module 01's queue ID is read at run time because module 01 is applied after module 04.
7. **A later correction (December 2026):** a later version of the same note that withdraws an entry is a correction, so the assessment is `supports_false`. The corpus label `t06_later_correction_withdraws_the_entry` and gold case `g10` agree. Two current clinicians in different documents who disagree stay `conflicting`.
9. **One reviewer role (December 2026):** the nurse reviewer and the Prior Authorization Specialist are one role. Reviews are unassigned, any holder of the reviewer role decides, and every review gets a workitem in the pack's queue (R16).
