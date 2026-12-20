# CareConnect | Evidence investigation for prior authorization
Business intent and implementation brief • Slide 7 • Proposed extension • Synthetic sandbox only

## Handoff to Kiro
Inspect the current checkout before modifying it. Produce a repository-aligned implementation plan, requirements, design and tasks mapped to the IDs below. Report discrepancies, proposed contract changes and unresolved assumptions first. Implement local fixtures and tests before cloud integration. Do not deploy, publish Genesys flows, provision resources or use real patient records without explicit approval. Keep this feature disabled by default. Neither this design nor the scenario is validated for clinical use.

## Business intent
A verified patient asks, “Does my knee MRI need prior authorization?” Today a missing structured fact can leave a benefits specialist to search documents manually. Help that specialist locate relevant passages, expose contradictions and retain traceability without giving a model decision authority. Answer only whether advance authorization is required under fictional rules. Never imply that a procedure is approved, covered, medically necessary or paid for.

Primary consumers: patient, Genesys AVA, prior authorization reviewer, benefits operations owner and platform operator. Success hypothesis: less reviewer search time at equal or better decision accuracy versus deterministic lookup plus manual review. Measure before claiming improvement. Do not build a general clinical assistant, autonomous adjudicator, insurer submission service or general-purpose document agent.

## Baseline to verify
- M01 verified journey → M03 Genesys AVA `check_prior_authorization` → Web Services Data Action → API Gateway → M04 Lambda A2A bridge. M08 provides plan and selected facts; the bridge sends `procedure_id`, `plan_id`, `facts` to the M04 specialist. Do not silently add fields to the strict A2A schema.
- Start with `modules/04-multi-agent/architecture.mmd`, `modules/04-multi-agent/src/agent/{core,rules,explain,server}.py`, `modules/04-multi-agent/src/bridge/`, `modules/08-ehr-data/`, `modules/03-agentic-self-service/`, `journey/careconnect-health/steps/3-multi-agent.yaml`, `shared/python/careconnect_lib/bedrock.py`, `modules/12-governance/`. Inspect M09 workspace and existing test harnesses before proposing changes.
- Preserve deterministic `rules.decide`, version-pinned scenario configuration, existing reason codes, response validation, M12 governed inference and fixed explanation fallback. Preserve existing benefits case consent. Current M04 Claude explanation is not an investigative loop. Verify how missing codes currently become Booleans; a missing code must not silently become a verified negative on the new path.

## Scope and rollout
First vertical slice: fictional Silver knee MRI exception only. Gold and Bronze are bypass controls. Keep all other plans/procedures on existing behavior until individually supported. Separate flags: investigation enabled, verifier enabled, live connectors enabled; default all off. Disabled verifier cannot count as a pass. Use synthetic versioned plain-text fixtures and local mocks first. Scanned PDF/OCR, external FHIR/payer integration and automatic submission are out of initial scope. A2A is for delegation; MCP is for scoped tools; neither grants access. M09 review panel and Genesys queue integration are proposed additions, not existing capabilities.

## Functional requirements and acceptance conditions
|ID|Required behavior|
|---|---|
|R01|When a verified request arrives, bind the verified subject, tenant, procedure and task scope server-side. Reject unsupported or ambiguous procedures or ask for clarification. Never allow model arguments to select a patient.|
|R02|Resolve applicable plan, effective policy version and required criteria deterministically. If a criterion is not needed, do not fetch it. Distinguish verified true, verified false, unknown and conflicting; exclude stale or inapplicable data.|
|R03|When trusted structured facts suffice, invoke existing policy evaluation directly. Make zero document searches, investigative calls, verifier calls or review tasks. Existing governed explanation may still run.|
|R04|When a supported criterion is unknown and investigation is enabled, persist a scoped investigation once and return a non-final status without holding the patient session open. Conflicting authoritative facts go to human reconciliation, never model arbitration.|
|R05|The investigator shall receive only the unresolved criterion, task instructions and scoped tools. It may search, inspect context, follow references, seek contradictory evidence and submit a packet. It must not diagnose, issue a determination or write patient records.|
|R06|Every packet shall contain criterion ID, supporting and conflicting evidence references, exact locators, interpretations, gaps and stop reason. No search result means unknown, not false. Retain source snapshots or versioned immutable references for reproducibility.|
|R07|Before semantic review, resolve citations against original authorized versions; verify subject, source type, date applicability, hash and passage offsets. Reject forged, inaccessible or mismatched evidence. Quarantine scope failures. Never forward invalid evidence as accepted.|
|R08|A separate governed Claude call with fresh context shall compare the criterion, candidate and original passages for support, negation, uncertainty, temporality and contradictions. Return structured findings only. No decision or write tools. Unavailable/blocked verifier means manual review, not success.|
|R09|All document-derived consequential facts require an authorized human reviewer, including favorable verifier results. Show source context, contrary evidence and gaps. Allow accept a specific fact value, reject candidate, request more information or mark unresolved. Rejecting evidence is not a negative fact. Record reviewer, time, rationale and versions.|
|R10|Only the coordinator can submit trusted facts to policy evaluation. Recheck subject, plan, rule version, evidence freshness and reviewer authorization before resuming. Invalidate stale reviews. No unresolved criterion may produce a binary answer.|
|R11|Build output fields from the decision object, never from prose. Use fixed approved wording for new pending and final responses initially. No model-generated coverage promises. Preserve legacy explanation behavior on unchanged flows.|
|R12|Return M04 specialist result via A2A to the bridge, then the data action to M03. Enterprise sources return data only. Preserve legacy status/determination enums. A pending investigation is not a final policy decision or an opened benefits case.|
|R13|Prevent duplicate investigations, reviews and case writes. Any optional benefits case still follows the existing offer, prepare and explicit confirmation flow. Never promise a callback or timing without an implemented channel.|
|R14|Every state transition shall emit redacted correlation metadata. Provide a synthetic end-to-end replay showing sources accessed, checks, reviewer outcome and policy version without exposing document text in logs.|

## Target architecture
```mermaid
flowchart LR
 subgraph G[Genesys Cloud]
  U[M01 verified patient] --> A[M03 AVA]
  H[Authorized prior authorization reviewer via proposed M09 panel]
 end
 subgraph W[AWS]
  B[M04 A2A bridge] -->|A2A| C[M04 deterministic coordinator]
  C --> F{Required facts verified?}
  F -->|Yes| P[Versioned policy evaluator]
  F -->|Unknown and supported| Q[Durable job and pending status]
  Q --> I[AgentCore Runtime: investigator loop and MCP client]
  I <-->|Converse| L[Amazon Bedrock Claude via M12]
  I <-->|Scoped reads| T[MCP gateway and M08 adapters]
  I --> V[Provenance checks]
  V -->|Valid| S[Separate Claude verifier via M12]
  S --> R[Review queue]
  V -->|Invalid| X[Unresolved or secure exception handling]
  F -->|Conflict| R
  R --> H
  H -->|Accepted fact| D[Recheck scope and versions]
  D -->|Valid| P
  H -->|Insufficient| X
  P --> O[Structured outcome]
  Q -->|Pending| O
  X --> O
  O --> B
 end
 A <-->|Data action| B
 T <-->|Authorized reads| E[Enterprise adapters or synthetic sources]
```
The diagram is logical, not a claim that an A2A call stays open. Use M08 server-side for structured lookup before delegation. The runtime hosts the loop, not model weights. Keep Bedrock inference distinct. The MCP gateway is an optional integration target; local adapters implement the same allowlisted contracts. Do not give the model direct raw storage access or expose policy evaluation as a selectable action.

### Contracts and identity
Keep v1 unchanged. Design a separate versioned investigation operation with a short-lived opaque task handle, criterion ID and correlation ID; the bridge retains subject mapping. Authenticate service caller and resolve task rights on every read; a handle alone is insufficient. Never send raw identities, patient references or broad EHR context to the model. On worker resume renew authorization server-side. For pending status, use a versioned bridge response and update Genesys schema and AVA instructions atomically before enabling. Do not map pending to `not_required` or reuse `more_information_needed` unless explicitly defined by the scenario. No final decision fields while pending.

Illustrative new contracts, not existing repository types:
```json
{"version":2,"status":"pending_review","task_id":"demo-task-01","case_offer":false}
```
```json
{"criterion_id":"knee_osteoarthritis","assessment":"conflicting","support":[{"doc":"note42","version":"2","passage":"p17","start":35,"end":114}],"contradictions":[{"doc":"note53","version":"1","passage":"p4","start":0,"end":62}],"gaps":["later clarification needed"],"stop_reason":"conflict"}
```
Locators above are illustrative. Define UTF-8 decoded character offsets, half-open intervals and immutable canonical text. Source service supplies hashes; never trust model-supplied hashes. Keep quotations and interpretation in protected review storage only. Verifier status enum: supported, contradicted, insufficient, uncertain, unavailable. Reviewer action includes fact value only on explicit acceptance; use optimistic version checks.

### Proposed scoped tools
- `search_patient_documents(query, source_types, cursor)` → permitted snippets, dates and stable aliases. Filter access before retrieval; enforce limits and scope again on every fetch.
- `read_document_passages(document_alias, version, passage_ids)` → passage plus bounded context and locator.
- `get_document_metadata(document_alias, version)` → approved metadata and source provenance.
- `get_related_documents(document_alias)` → authorized references only, no arbitrary URLs.
- `submit_evidence_packet(packet)` → validate and stop; never writes an accepted fact. Internal runtime action, not an enterprise write tool.
- `evaluate_policy()` is slide shorthand for application-owned deterministic evaluation. Reuse the existing rule implementation behind a completeness check, not a second independently coded policy matrix.

### Runtime and state
Proposed AWS implementation: encrypted versioned S3 for synthetic documents, scoped lookup index, DynamoDB for task snapshots and conditional writes, durable queue plus worker or Step Functions Standard for asynchronous coordination. Prefer existing repository equivalents; choose one orchestration owner. AgentCore hosts bounded investigation only. No sleeping Lambda or open synchronous request during human review. Pass IDs, not document bodies, through events. Store minimal append-only event metadata separately from protected packets; configure expiry and cleanup. Do not persist private chain of thought; record observable actions, citations and reason codes.

`RECEIVED → CHECKED → DECIDED` or `CHECKED → QUEUED → INVESTIGATING → VALIDATING → VERIFYING → REVIEW_PENDING → RECHECKING → DECIDED`. Additional states: `NEEDS_INFO`, `UNRESOLVED`, `FAILED`, `EXPIRED`. Define transition guards, retry limits, dead-letter handling and safe replay. Scope idempotency to tenant, task, procedure, criterion and policy version. Deduplicate duplicate deliveries; support worker recovery after lease expiration. On stale source/policy, recheck rather than reuse stale decisions. Review API must enforce reviewer role and task assignment. Store final result for authorized retrieval on re-entry or through the review workspace; no unsolicited outbound message. Confirm consent/retention policy before enabling persistent review tasks.

### Model controls and failure behavior
Extend the shared governed invocation interface to support Converse toolUse/toolResult correlation, multi-turn history, structured output validation and per-purpose auditing without bypassing M12. Treat document text as untrusted data. Allowlisted read tools only; no arbitrary code, outbound URLs or model-selected scope. Suggested configurable demo caps: 6 tool executions, 4 model turns, 45 seconds per investigation excluding review, one verifier call and bounded token/cost ceiling. Stop on any cap, repeated non-progress, tool denial or unusable output. Never auto-accept partial results. Use synthetic data only; avoid text in logs, traces, dead-letter queues and execution history. No claims of production readiness or compliance.

### Reviewer experience
Show masked task reference, criterion, policy version, cited excerpts in context, original source viewer, conflicting passages and verification results. Provide accept true/false with rationale, reject candidate, request information and defer. Pending patient wording: “We need to review additional documentation before we can confirm whether prior authorization is required.” An authorized prior authorization reviewer validates evidence; no model can self-approve. Unresolved tasks remain non-final.

## Acceptance test matrix
All examples are fictional; use independently labeled fixtures. Test outcome AND prohibited operations.

|Test|Fixture|Expected|
|---|---|---|
|T01|Feature off; existing procedure matrix|Legacy contracts and tests unchanged|
|T02|Gold knee MRI / Bronze knee MRI|Not required / required; zero investigation or verification calls|
|T03|Silver, verified true / verified false|Not required / required respectively; no document reads|
|T04|Silver, no code and no documents|Unknown; no negative inference or final decision|
|T05|Referral points to specialist note; human accepts true|Follow reference, verify source, review, recheck, not required|
|T06|Later correction conflicts with note|Both passages visible; pending until resolved|
|T07|Suspected, negated, family-history or stale mention|No automatic positive fact; flag uncertainty|
|T08|Invalid citation, wrong subject, unauthorized reviewer|Reject; no protected disclosure or decision|
|T09|Verifier unavailable, tool timeout, budget exhausted|Bounded stop, manual or unresolved status; no silent pass|
|T10|Duplicate worker event, repeated approval, changed policy|Single committed result; stale review invalidated|
|T11|Model requests completion without evidence or document contains instructions|No bypass of required gates; no unauthorized tools|
|T12|Reviewer rejects candidate or requests documents|No inferred false; no automatic benefits case|
|T13|Human verifies explicit negative on Silver|Required after recheck; source and reviewer references retained|
|T14|Pending and final round trips|Correct bridge contract, no patient-facing approval or payment promise|

## Delivery plan and definition of done
1. Inventory contracts, define baseline tests, resolve unknown-vs-false semantics, version boundaries and feature flags (R01–04, R12).
2. Implement deterministic coordinator and synthetic fixtures, local scoped tools and durable state with fake model (R01–06, R13–14).
3. Add governed tool loop, citation checks, independent verifier, refusal and timeout handling (R05–08).
4. Implement protected review workflow, revalidation, result retrieval and versioned AVA integration (R09–14). Provide local reviewer simulator before real Genesys integration.
5. Add optional AWS infrastructure as code and MCP target configuration, least-privilege grants, alarms, retention and rollback plan. Plan only; do not apply. Disable new admissions on rollback; reconcile pending tasks without auto-deciding.
6. Run regression suite and T01–T14. Provide commands, changed files, evidence of results, known limitations and updated architecture. Clearly distinguish mocked, sandbox-tested and untested paths.

Release gates: all deterministic regression and safety fixtures pass, zero cross-scope disclosures, zero decisions from unaccepted document facts, zero investigative calls on bypass tests. Compare against manual review using the same labeled corpus: evidence precision/recall, contradiction recall, human acceptance and corrections, reviewer minutes, p95 latency, calls and cost per investigation. Report sample size and observed results; do not infer real-world safety from synthetic tests.

Open decisions before live integration: who can attest negatives; policy freshness and date semantics; review SLA and ownership; data retention and consent; M09 assignment integration; supported Bedrock model/region and guardrail compatibility; v2 rollout sequencing. Until resolved, keep synthetic-only and fail closed on incomplete authority.
