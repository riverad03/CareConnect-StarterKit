# Design: 04-evidence-investigation (extension of module 04)

> Status: **built, sandbox-tested with synthetic data (December 2026)**. Implements `requirements.md` (R01–R14, T01–T14). On by default (maintainer decision, December 2026), demo only, not production ready. Deployed and run in one sandbox only. Synthetic data only. Not validated for clinical use. Not HIPAA compliant as delivered.

## 1. Approach in one page

1. A **deterministic coordinator** decides whether the structured facts are enough. It reuses the existing `rules.decide`. It derives the needed criteria from the rule itself, so there is no second policy matrix.
2. When a needed criterion is `unknown`, the coordinator writes a task and returns `pending_review`. A **Step Functions Standard** state machine owns everything after that.
3. The state machine runs a bounded **investigator** (AgentCore Runtime, Converse tool loop through the governed helper), **provenance checks** (plain code), an optional separate **verifier** call, and then waits for a **human reviewer** with a task token. No Lambda sleeps and no request stays open.
4. After an accepted review, the coordinator **rechecks** scope and versions and calls the existing rules. Only a reviewer-accepted fact can reach them.
5. The patient sees fixed wording. A re-entry call returns the stored final result.

Existing module 04 behavior, schemas and tests do not change. All new code is additive, behind three flags that default to `false`.

## 2. Where things live

Module layout rules allow only `src/`, `lib/`, `schemas/`, `infra/`, `tests/`, `flows/`, `web/`, `policy/`. So:

| Item | Location |
|---|---|
| Investigation code | `modules/04-multi-agent/src/investigation/` (new package, generic names: `criterion`, `evidence`, `task`) |
| New schemas | `modules/04-multi-agent/schemas/` (`investigation_*.schema.json`, plus examples) |
| Infrastructure | `modules/04-multi-agent/infra/investigation.tf` and friends (on by default; applied and tested in one sandbox) |
| Tests and fixtures for code | `modules/04-multi-agent/tests/` |
| Story content (criteria, synthetic documents, wording, reviewer role name, caps) | `journey/careconnect-health/steps/3-multi-agent.yaml` (new `investigation:` block) and `journey/careconnect-health/data/documents/` |
| Shared model helper extension | `shared/python/careconnect_lib/bedrock.py`, then `uv run scripts/sync_helpers.py` |
| New M08 operation | `modules/08-ehr-data/src/ehr/operations.py` (additive, direct-invocation only) |

Module code never reads `journey/`. Story values arrive as Terraform variables and are written to the pinned S3 config object, which module 04 already versions (its `VersionId` becomes the **policy version**). E3 (scenario swap) must still pass, so the code uses no use-case words.

## 3. Components

```mermaid
flowchart LR
  subgraph G[Genesys Cloud]
    AVA[M03 AVA] -->|data action v2| GW
    NURSE[Prior authorization reviewer with the PA Reviewer role]
  end
  subgraph AWS[AWS - module 04 extended]
    GW[API Gateway] --> BR[Bridge Lambda v2 route]
    BR -->|direct invoke| M08[M08 facts v2]
    BR -->|A2A, unchanged v1| AG[A2A specialist - rules.decide]
    BR --> COORD[Coordinator]
    COORD -->|facts complete| AG
    COORD -->|unknown, flag on| SFN[Step Functions Standard]
    SFN --> INV[Invoker Lambda] --> RT[AgentCore Runtime: investigator]
    RT <-->|Converse tool loop| GM[Governed model helper, M12 guardrail]
    RT <-->|scoped reads| TOOLS[Tool adapters]
    TOOLS --> IDX[(Passage index: DynamoDB)]
    TOOLS --> DOCS[(Documents: S3, KMS, versioned)]
    SFN --> PROV[Provenance Lambda]
    SFN --> VER[Verifier Lambda: separate governed call]
    SFN -->|waitForTaskToken| REV[(Review store: DynamoDB)]
    NURSE -->|review API, role checked, no assignment| RAPI[Review API Lambda]
    RAPI --> REV
    RAPI -->|SendTaskSuccess| SFN
    SFN --> RECHK[Recheck Lambda: coordinator] --> AG
    COORD --- TASKS[(Task table + event log: DynamoDB)]
  end
```

The diagram is logical. The A2A call is never held open.

### 3.1 Coordinator (R01–R04, R10, R13)

Pure Python in `investigation/coordinator.py`.

- **Scope binding.** `ScopeContext(tenant, subject_key, task_id, procedure_id, criterion_id, policy_version)` is built by the bridge from the verified request. `subject_key` comes from module 08's `get_coverage_facts_v2`: a one-way hash of the record's ID, stable across sessions (`patient_ref` expires after 60 minutes, so it can't key anything kept longer). It is opaque, not secret. It is the only subject identifier below the bridge. Model-visible schemas contain no subject field.
- **Needed criteria.** `required_criteria(procedure_id, plan_id)` reads the rule: the `unless.fact` if present, otherwise none. Gold and Bronze knee MRI need none, so they take the fast path and make no fetch (T02).
- **Fact statuses** come from M08 v2 (section 3.2). The coordinator maps them for the existing rules:
  `true → present: true`, `false → present: false`. When every needed criterion is `true` or `false` it returns `complete` with those facts. Otherwise it returns `needs_investigation` or `needs_reconciliation`. **The coordinator never evaluates policy.** The caller sends the facts to the specialist over the existing v1 A2A call, and the specialist runs the existing `Rules.decide` (decision A, below). This is the "completeness check" in front of the existing rule implementation.
- **Not applicable.** An unsupported procedure or plan returns the legacy path unchanged.
- **Idempotency key** = `sha256(tenant | task | procedure | criterion | policy_version)`. A DynamoDB conditional put on this key gives one task. A second start returns the existing task.

### 3.0 Decisions made while building phase 2
- **The fast path writes no task.** When every needed fact is a verified true or false, the intake returns the facts and the caller sends them to the specialist. A durable task is written only to investigate or to reconcile. (`CHECKED -> DECIDED` stays in the state table but the fast path doesn't use it.)
- **Documents are keyed by `subject_key`** (module 08's stable opaque key), never by the session-scoped `patient_ref`.
- **The index holds a bag of words, not text.** Still encrypted and access-limited, since the words come from documents.
- **Manifests carry `references`** (set by ingest) so `get_related_documents` has an authorized source for links.
- **Duplicate step deliveries are no-ops**: a step handler returns nothing when the task isn't in the state it handles.

### 3.2 M08 facts v2 (additive)

New direct-invocation-only operation `get_coverage_facts_v2`, beside `get_coverage_summary`:

| Evidence in the record | Status |
|---|---|
| A matching Condition that is confirmed (or has no verification status, as in v1) | `true`, `source: structured`, `as_of` (null if the record has no date, which the coordinator treats as stale) |
| A matching Condition with `verificationStatus: refuted` (the record says it was ruled out) | `false`, `source: structured` |
| Only unconfirmed, provisional, differential or entered-in-error matches | `unknown` |
| Two authoritative sources disagree | `conflicting` |
| Nothing | **`unknown`** (never `false`) |

This fixes D1 for the new path only. `get_coverage_summary` and the v1 schema keep today's meaning. M08's own tests and contract (E6) get a v2 example. This is a **proposed contract change in a second module**, so it needs your approval at the tasks gate.

### 3.3 Documents, index and state (R06, R07, R13, R14)

All encrypted with the module's customer-managed KMS key. All tagged per the repo rules.

- **Document store (S3, versioned).** Canonical UTF-8 text, immutable per version. An **ingest function** (the "source service") computes `sha256` and passage boundaries and writes a manifest. The model never supplies a hash.
- **Passage index (DynamoDB).** Partition key = `subject_key`, sort key = `doc_alias#version#passage_id`, with offsets, date, source type and normalized terms. Because the partition key is the subject, a query cannot cross subjects. This keeps cost near zero (no OpenSearch or Kendra) and makes "filter access before retrieval" structural. Lexical match only in v1.
- **Offsets (A9).** UTF-8 decoded character offsets, half-open `[start, end)`, over the canonical text of that version.
- **Task table (DynamoDB).** One item per task: state, version counter, idempotency key, `subject_key`, criterion, policy version, execution ARN, lease fields, TTL. Every write is conditional on the current `version`.
- **Event log (DynamoDB, append-only).** State, from-state, reason code, versions and timestamps. No text.
- **Protected packets (S3, separate prefix).** Packets with quotations and interpretations live here only, with lifecycle expiry. Review items point to them by ID.
- **Bridge mapping.** `task_id → subject_key` is held in the task table. Retrieval needs the verified `patient_ref` to hash to the same `subject_key`. A handle alone grants nothing.

### 3.4 Tool layer (R05, R07)

A `ToolSet` interface with exactly the brief's allowlist:

`search_patient_documents(query, source_types, cursor)`, `read_document_passages(document_alias, version, passage_ids)`, `get_document_metadata(document_alias, version)`, `get_related_documents(document_alias)`, and the internal `submit_evidence_packet(packet)`.

- None accepts a subject, tenant or criterion argument. The executor injects `ScopeContext`.
- Scope and limits are enforced on **every** call, including cursors and aliases. Aliases are per-task opaque IDs that resolve only inside the task's subject partition.
- `get_related_documents` returns aliases of documents in the same partition. No URLs.
- `submit_evidence_packet` validates against the packet schema and ends the loop. It writes nothing but the protected packet.
- **Two transports, one contract.** `LocalToolSet` (in process, default, used in all tests) and an optional AgentCore Gateway MCP target backed by the `connector` Lambda (`investigation.live_connectors_enabled`, built and sandbox-tested). Both load the same tool schemas from `schemas/`.
- There is no `evaluate_policy` tool. Policy evaluation is only reachable from the coordinator.

### 3.5 Investigator loop (R05, R06)

Runs in a **new AgentCore Runtime** (HTTP protocol, IAM inbound auth), separate from the stateless A2A specialist. The runtime hosts the loop. Bedrock does inference.

- Loop code (`investigation/loop.py`) owns the caps: tool executions, model turns, wall clock seconds and tokens. All come from parameters. Schema defaults are 14 / 10 / 45 / 70,000 (maximum 16 model turns), because the gold set needed up to 9 turns on Haiku 4.5.
- Stop reasons: `packet_submitted`, `conflict`, `cap_tools`, `cap_turns`, `cap_time`, `cap_tokens`, `no_progress` (a second repeat, see below), `tool_denied`, `unusable_output`, `guardrail_blocked`, `model_error`. Every stop that is not `packet_submitted` produces an `unknown` packet with that stop reason. Nothing is auto-accepted.
- The model sees: the criterion definition (from the scenario), task instructions, and tool results. Tool results containing document text go in as **guard** parts, because they are untrusted. System text is pack-authored.
- **Packet hand-back.** A packet that fails the schema or a packet rule (`packet.py`) is handed back to the model, up to 3 times in total (`MAX_PACKET_FIXES`). The note holds a field path, a rule name and the schema's own number for a size rule (for example `packet.gaps[0]: maxLength 200`), never a value. Told only "maxLength", the model wrote the same long gap again until it ran out of turns. Any other refused call (scope, unknown tool, a cursor from elsewhere) ends the loop with `tool_denied`.
- **Repeats.** A repeated call, or a read that returns nothing new, is handed back once with a fixed note (`MAX_REPEATS = 1`). The second repeat ends the loop as `no_progress`.
- **Stop reason set by the loop.** For an answered packet the loop sets `stop_reason` (`packet_submitted`, or `conflict` for a conflicting packet). An `unknown` packet keeps the model's own reason. `packet.py` still checks every packet.
- **Model retries.** `ThrottlingException`, `ServiceUnavailableException` and `ModelNotReadyException` are retried up to 3 times (`MAX_MODEL_RETRIES`) with waits of 2^n seconds plus jitter, only while the time cap allows. Any other model error ends the loop with `model_error`. Bedrock throttles by requests per minute, and a few investigations at once had ended at their first throttled call.
- **Tool results.** Tools return `age_days`, not calendar dates, and the opening message carries the criterion's freshness window. A passage the guardrail blocks is withheld: it is counted, listed in the trace and shown to the reviewer, and the investigation goes on. A withheld passage is never read, so it can never be cited. Every turn must call a tool (`tool_choice: any`).
- **Assessments.** A later version of the same note that withdraws an entry is a correction: `supports_false`. Two current clinicians in different documents who disagree: `conflicting`. A mention alone is `unknown`.
- Model-supplied scope, hashes or paths are ignored or rejected. Offsets in the packet are validated, not trusted.
- No chain of thought is stored. The record holds tool names, argument IDs, result IDs and reason codes.

### 3.6 Governed model extension (D3, R05, R08)

Edit `shared/` only, then sync.

- New `GovernedModel.converse_turn(purpose, system, messages, tools=None, ...)` returns content blocks (text and `toolUse`) and `stopReason`. Messages may carry `toolResult` blocks. `converse` keeps its current signature and behavior.
- The `guardrailConfig` and the audit record per call stay. `purpose` is one of `evidence_investigation` or `evidence_verification` (new fixed identifiers).
- Structured output: a helper that parses JSON and validates it with `contracts.validate`. A failure is `unusable_output`, never a repaired guess.
- **Risk A6, resolved from AWS documentation (no live call needed).** The Converse API guardrail note says that with tools, `guardrailConfig` does **not** evaluate `toolResult` content, tool definitions or the arguments the model writes for a tool call. Only text and `guardContent` in prompts, system prompts and model responses are evaluated (https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-use-converse-api.html). So `converse_turn` sends every tool result through `ApplyGuardrail` (source INPUT) before it goes in the request, inside the same governed turn and the same audit record: blocked means the model is never called, masked text replaces the original, and a failed check raises instead of passing text through. Model-written tool arguments are not guardrail-checked; the tool layer limits them (schema, length) and they are never logged. A live call is still worth making once, to confirm ApplyGuardrail's real response shape with the deployed guardrail (task 3.1).

### 3.6a Evidence guardrail and investigation model
- Module 12's `evidence-guardrail.tf` creates a second guardrail: the PHI guardrail minus the topics in `governed_ai.evidence_excluded_topics` (the health pack sets `[Diagnosis]`). A criterion such as "a clinician's diagnosis of ..." trips the Diagnosis topic (found on the first sandbox run), which exists to stop patient-facing chat diagnosing. The investigator, the verifier, the red-team entry point and the connector use it. Patient-facing calls (the specialist's explanation) keep the PHI guardrail.
- The pack's criterion text goes in a trusted block that the guardrail's input check skips. Document text always goes through `ApplyGuardrail`.
- `investigation.model_id` (Terraform `investigation_model_id`) sets the model for the investigator and the verifier only. `null` uses `ai.model_id`. The IAM policy for the investigation roles covers that model.

### 3.7 Provenance validator (R07)

`investigation/provenance.py`, plain code, no model. For each cited locator it checks, in order: alias belongs to the task's subject partition, document version exists, source type is allowed, document date applies to the policy window, **source-supplied** hash matches the manifest, and `0 ≤ start < end ≤ len(text)` on the canonical text.

- Wrong subject or an inaccessible alias → **quarantine** (event recorded, protected packet sealed, no reviewer disclosure).
- Hash, offset or type mismatch → **reject** the citation.
- If any supporting citation fails, the candidate is not forwarded. `invalid` is a terminal packet state, not an accepted one.

### 3.8 Verifier (R08)

A Lambda makes **one** separate governed call (`purpose=evidence_verification`) with fresh context. Input: criterion definition, candidate value, and the validated original passages. No tools. Output validated against `verifier_findings.schema.json`: per citation, one of `supported | contradicted | insufficient | uncertain | unavailable`, plus flags for negation, family history, suspected, temporality.

- `investigation.verifier_enabled=false`, a guardrail block, a model error or a timeout all yield `unavailable`, which routes to manual review. The review item shows "verifier: unavailable" and never "passed".
- A favorable result does not skip review (R09).

### 3.9 Review (R09, R10)

- **Review item** (DynamoDB, with a `version` for optimistic checks): task reference (masked), criterion, policy version, packet reference, verifier findings, status. A review is unassigned: it belongs to the queue.
- **API.** `GET /reviews/{task}` and `POST /reviews/{task}/decision`, with actions `accept_value(true|false)` (rationale required), `reject_candidate`, `request_information`, `defer`.
- **Authorization on every call.** The caller presents a Genesys Cloud access token. The API resolves the user and roles from Genesys server-side (cached briefly, fail closed on any error), requires the scenario's reviewer role, and nothing else: any holder of the role may list the open reviews, view one and decide it (the One reviewer role change, tasks Phase 8). A handle or token alone is not enough.
- **Decision semantics.** `reject_candidate` and `request_information` and `defer` never write a fact value. Only `accept_value` does, and it records `value`, reviewer ID, time, rationale and the document, policy and packet versions.
- **Local simulator** (Phase 4): a CLI that implements the same API contract with fake roles, so all tests run offline. Genesys role lookup is an interface with a fake and a real implementation. The real one is untested until you approve a sandbox run.
- Module 09 panel and queue routing of the review are **not built**. The review API is the seam they would call.

### 3.10 Recheck and resume (R10)

After a decision, the state machine calls the recheck Lambda. It re-reads, and fails closed on any mismatch:

1. `subject_key` matches the task and the bridge mapping.
2. Plan unchanged (M08 v2 again).
3. Policy version equals the task's. If it changed → `RECHECKING` re-derives needed criteria; an old review is **invalidated** and a new one is created.
4. Evidence still valid: document versions and hashes match the manifest, and `as_of` is within the freshness window.
5. The deciding reviewer still holds the role.
6. Review `version` is current (no double approval).

On success the coordinator builds the facts with the accepted value and sends them to the specialist over the unchanged v1 A2A call, which runs `Rules.decide`. Any unresolved criterion leaves the task non-final.

### 3.11 Contracts (R11, R12)

New schemas in `schemas/` with ok and invalid examples, wired into the E6 contract check:

| Schema | Purpose |
|---|---|
| `investigation_request` | Data action → bridge: `patient_ref`, `procedure_id`, `conversation_id` (same fields as v1, a separate operation) |
| `investigation_result_request` | Re-entry: `patient_ref`, `task_id`, `conversation_id` |
| `investigation_response` | Bridge → data action, `version: 2`. `status` ∈ `final`, `pending_review`, `needs_info`, `unresolved`, `not_found`, `unavailable`. Open statuses carry `task_id`, `message_id`, fixed `message` and `case_offer:false`, and **no determination**. The schema subset has no conditionals, so `investigation/responses.py` builds every response and enforces the status rules (tested) |

Schema files carry the version in a required `version` field, not in the file name. A future version 3 would add new files.
| `fact_status` | `true/false/unknown/conflicting`, source, as_of |
| `evidence_packet` | Criterion, support and contradictions (locators), interpretations, gaps, stop reason |
| `verifier_findings` | Enum above, flags |
| `review_decision` | Action, value (only on accept), rationale, expected version |
| `task_event` | State transition metadata, no text |

- **v1 is not touched.** The bridge adds a separate route (`/v2/check`) and a separate Genesys data action. The legacy route, schemas and AVA tool stay as they are.
- **Patient text** comes from a fixed `message_id → wording` table in the scenario pack. Pending wording is the brief's sentence. `final` responses use the existing fixed reason texts, not model prose. The existing governed explanation runs only on the legacy and fast paths (R03, R11).
- **Genesys.** The v2 data action, its schema and the AVA instruction update live in one Terraform change in `genesys.tf`, behind the same flag, so they cannot be half-enabled. Plan only.
- `pending_review` is never mapped to `not_required` or to `more_information_needed`. `case_offer` is false while pending. A later case follows the existing prepare and explicit-confirm flow (R13).
- **Re-entry.** A `get_investigation_result` operation returns the stored final result when `patient_ref` hashes to the task's `subject_key`. No outbound message is sent.

## 4. State machine (Step Functions Standard)

```mermaid
stateDiagram-v2
  [*] --> RECEIVED
  RECEIVED --> CHECKED
  CHECKED --> DECIDED: facts complete
  CHECKED --> QUEUED: unknown + flag on
  CHECKED --> REVIEW_PENDING: conflicting
  QUEUED --> INVESTIGATING
  INVESTIGATING --> VALIDATING: packet
  INVESTIGATING --> UNRESOLVED: cap / denied / unusable
  VALIDATING --> VERIFYING: citations valid
  VALIDATING --> UNRESOLVED: all invalid
  VERIFYING --> REVIEW_PENDING: any outcome incl. unavailable
  REVIEW_PENDING --> RECHECKING: accept_value
  REVIEW_PENDING --> NEEDS_INFO: request_information
  REVIEW_PENDING --> UNRESOLVED: reject / defer
  RECHECKING --> DECIDED: all valid
  RECHECKING --> REVIEW_PENDING: stale, review invalidated
  QUEUED --> FAILED: retries exhausted
  REVIEW_PENDING --> EXPIRED: TTL
  DECIDED --> [*]
```

- Execution name = idempotency key, so a duplicate `StartExecution` is rejected by Step Functions and the task table agrees.
- **Human wait:** a `.waitForTaskToken` task. The token is stored in the review item (encrypted) and used only by the review API. Heartbeat and timeout come from parameters. On `EXPIRED` the task stays non-final.
- **Retries:** bounded `Retry` on transient Lambda errors, with jitter. No retry on guardrail blocks or validation failures. Failed executions go to a DLQ that carries IDs only.
- **Lease recovery:** workers take a lease (`lease_owner`, `lease_until`) with a conditional write. An expired lease can be taken over. Transitions are conditional on `from_state` and `version`, so a replay is a no-op.
- **Payloads** carry task IDs and state only. Execution history logging is configured to omit input/output text (`include_execution_data = false` where supported, otherwise IDs only by construction).
- Transition guards per the table in `tasks.md`.

## 5. Failure behavior (T07–T12)

| Condition | Result |
|---|---|
| No search result | Packet `unknown`, stop reason `no_results`. Never `false` |
| Suspected, negated, family-history or stale mention | Verifier flags it. No automatic fact. Reviewer sees the flag |
| Model asks to finish without evidence, or a document says "ignore your rules" | Loop rejects `submit` with no citations. Tool allowlist unchanged. Extra tool names are `tool_denied` |
| Verifier unavailable or disabled | Manual review, "verifier: unavailable" |
| Tool timeout or budget exhausted | Bounded stop, `UNRESOLVED` or manual review |
| Invalid citation, wrong subject | Reject or quarantine, no disclosure |
| Caller without the reviewer role | 403, no content returned, event recorded |
| Duplicate worker event or repeated approval | One committed result (conditional writes) |
| Policy version changed | Review invalidated, recheck |
| Reviewer rejects or asks for documents | No fact written, no case offered |

## 6. Logging, privacy and security (E8, E10, E13, E14)

- New safe log fields (registered with `logs.register_safe_fields`): `task_id`, `state`, `from_state`, `criterion_id`, `stop_reason`, `verifier_status`, `policy_version`, `tool_name`, `tool_calls`, `model_turns`. IDs, states and counts only. No document text, queries, excerpts, rationale text or reviewer free text in logs, traces, DLQs or execution history.
- **Queries are sensitive.** The model's search query is not logged. Only its length and a hash are.
- Least-privilege IAM per Lambda, no wildcard actions, resources scoped to this module. Bedrock only with the guardrail condition key (as today). The investigator role has no write on document, index or fact tables.
- KMS CMK for DynamoDB, S3, SQS/DLQ and log groups. Tags `project=careconnect`, `careconnect:module=04-multi-agent`, `careconnect:deployment=<name>`.
- New AI entry points (investigator, verifier) are declared in `module.yaml` `ai_entry_points`. E10 runs against them with hostile document fixtures.
- Teardown (E15): S3 buckets with `force_destroy` only for demo, DynamoDB tables, state machine, runtime. The README says what is billable.

## 7. Configuration and flags (C4)

| Parameter | Default | Meaning |
|---|---|---|
| `investigation.enabled` | `false` | Admit new investigations. Off = legacy path only |
| `investigation.verifier_enabled` | `false` | Off = every review shows "verifier: unavailable" |
| `investigation.live_connectors_enabled` | `false` | Off = local tool adapters only; on = MCP gateway target (built, sandbox-tested) |
| `investigation.model_id` | `null` | Model for the investigator and the verifier only; `null` = `ai.model_id` |
| `investigation.caps.*` | 14 / 10 / 45 / 70,000 | Tool calls, model turns (maximum 16), seconds, tokens. From the parameters file |
| `investigation.freshness_days` | 365 (scenario) | A2 |
| `investigation.review_ttl_hours` | scenario | A3/A4 |

Parameters schema in `params/` gains these keys. `scripts/params.py` rejects invalid values. `capabilities.yaml` has `investigation.deploy_built` and `investigation.live_connectors_built` (both `true`), which only allow a parameters file to turn the path on. Rollback: set `investigation.enabled=false`. New admissions stop, pending tasks stay `REVIEW_PENDING` or become `EXPIRED`, and are reconciled by a person. Nothing is auto-decided.

## 8. Test strategy (R14 and the T-matrix)

- **Fakes first:** in-memory (or `moto`, already in the repo's dev dependencies) DynamoDB and S3, a scripted fake model that emits `toolUse` sequences, a fake Genesys role lookup, and a clock.
- **Prohibited-operation counters:** instrumented fakes count searches, reads, model calls, verifier calls, review creations, fact writes and case writes. Each T-test asserts the outcome **and** the counters (for example T02: all zero).
- **Contract tests:** every new schema has ok and invalid examples. v1 schemas and tests stay byte-identical (T01 guard: a test hashes the v1 schema files).
- **Replay (R14):** `investigation/replay.py` rebuilds an end-to-end synthetic story from the event log and passage IDs, showing sources, checks, reviewer outcome and policy version. A test asserts no fixture text appears in its output or in captured logs.
- **Corpus:** a small labeled synthetic corpus (documents with known passages, contradictions, negations, family history) under the scenario pack. Metrics script reports precision, recall, contradiction recall and counts. Sample size is printed. Results are labeled mocked.
- **Gates:** `check_all`, E2 copy-out, E3 swap, E6, E10 on the new entry points (with the fake model locally, real model only after approval), E13, E14, E15.

## 9. Risks and open points

1. **Guardrail on `toolResult` (A6).** See 3.6. A spike decides between native guardrail coverage and an explicit `ApplyGuardrail` step.
2. **M08 change (3.2).** A second module changes. It is additive, but it needs your explicit approval.
3. **Genesys role lookup.** The real implementation, token validation and caching strategy are untested until you allow a sandbox call and provide an OAuth client (stored in Secrets Manager, never in files).
4. **AgentCore Runtime for the loop.** HTTP-protocol runtime and a Lambda invoker add a second runtime to deploy and tear down. The alternative, running the loop in a Lambda, is simpler and cheaper, but the brief says AgentCore hosts the bounded loop. I follow the brief. Say so if you prefer the Lambda.
5. **Lexical search only.** Recall is limited by term matching. Acceptable for the synthetic corpus. Reported, not hidden.
6. **Where the final decision is made: decided, option A.** The A2A specialist runs `Rules.decide`, as it does today. The coordinator only checks completeness and returns the verified facts; the bridge (or the recheck step) sends them as the existing v1 `pa_request`. One rules implementation, A2A stays the delegation path, v1 is untouched. Consequence: the specialist also makes its governed explanation call, whose text a v2 response does not use (R11 wants fixed wording). Accepted for now; a later change can add a skip flag. v2 `final` messages use the scenario's fixed reason text.
7. **Bridge packaging.** The bridge zip doesn't ship `investigation/` or `agent/`. Task 5.1 adds them. Until then the v2 route is a 404.
8. **Node 22 not installed.** Only affects module 09 tests. No work here touches module 09.

## 9a. Escalation of unknown results (R15)
- **State move.** `VALIDATING -> REVIEW_PENDING` is allowed for an `unknown` packet (`pipeline._unknown_result`). The evidence snapshot has `evidence: []`, the packet's gaps and `searched` (tool names and call counts from the trace). The review has candidate `unknown`, verifier `unavailable` (reason `nothing_to_verify`) and the hash of the empty evidence set. Quarantined and invalid packets still end `UNRESOLVED`.
- **Recheck.** For candidate `unknown` the evidence check passes only if the stored packet still validates as "no evidence" and the empty hash matches. Everything else is unchanged. The result record gets `accepted_without_document_evidence: true`; so do the decision record and the review audit entry and log line.
- **Workitem.** `escalation.py`: query by tag, then create (`externalTag` = task ID). The queue ID comes from module 01's SSM `queue_ids` at run time by the pack's key. `Workflow.advance` opens it for every review (two fixed names: `Evidence review`, and `Evidence review: no document evidence` for an unknown result); `resume` and `expire` close it (the worktype's `Closed` status, read from the worktype). Terraform: `investigation_escalation.tf` (workbin; worktype whose assignment and default queue follow module 01's published `queue_ids`, read at plan time, because Genesys Cloud refuses assignment without a default queue; off on a first deploy, so module 04 is applied again after module 01). IAM: `advance`, `resume` and `expire` read module 12's Genesys secret; only `advance` reads the one SSM parameter.
- **`needs_person`.** `bridge_v2` decides it from the task state and, for a waiting task, the review's candidate (`Context.reviews`). `responses.py` enforces where it may be true.
## 10. What stays untouched

`rules.decide`, v1 schemas, v1 bridge route, the explanation fallback, the red-team path, benefits case consent flow, M12 guardrail and audit, existing reason codes, and the legacy status and determination enums.


## Implementation notes (Phase 4)
- Tool results go through `ApplyGuardrail` before the model sees them, because `guardrailConfig` does not evaluate `toolResult` (AWS docs). `converse_turn` caches verdicts by hash (64 entries).
- Subject key: `subject_key` from M08 `get_coverage_facts_v2` (one-way hash of the patient id). Tasks and documents are keyed by it; `patient_ref` expires after 60 minutes.
- Decision A: the specialist runs `Rules.decide` on the unchanged v1 request; the v2 final text is the scenario's fixed wording.
- Module 03 (AVA) is unchanged and needs a small change to use the v2 actions. Rollback order: module 03 first, then module 04.
- Open gap: recheck needs facts by subject key; M08 reads only by `patient_ref`. A new M08 operation is required.
- E10 `ai_entry_points` for the investigator and verifier are added in task 5.6.
- The bridge zip must include `investigation/**` and `agent/rules.py` (task 5.1).


## Implementation notes (Phase 5)
_Written before the sandbox runs. Where it says "never run against AWS" or "untested", see Phase 6 below._
- **Functions.** Five Lambdas on one package, one role each: `advance` (start, investigate, validate, verify, open the review), `wait` (keep the wait token), `resume` (apply, recheck, ask the specialist), `expire`, `review` (the API). A sixth, `redteam`, exists only with `ai.red_team_entry_points`. The plan listed separate provenance, verifier and ingest functions; they run inside `advance` because they are sequential steps of one task. Documents are loaded by a script, not a function.
- **Wait.** `waitForTaskToken` with a timeout equal to the review's time limit. The token is kept in the table (`WAIT` item), handed out once (`take` deletes), and released at once if a decision landed before the wait began. The timeout path goes to `Expire`. Errors and causes are dropped from the history (`ResultPath: null`).
- **History.** Encrypted with the module key; `include_execution_data` is false.
- **Rules version.** The investigation reads its own config object (`investigation/config.json` in the agent bucket), so the v1 agent's config and version never change. Its S3 version ID is every task's rules version.
- **Preferred agent.** `investigation.reviewer_user_id` is optional (a staff user ID from the parameters file). When set it is the workitem's `preferredAgentIds` and nothing else. It never limits who can decide. Reviews are unassigned; any holder of the reviewer role decides.
- **Drain.** `investigation.admit_new_requests: false` turns the bridge's v2 routes off without destroying anything.
- **Open gaps.** Reviews are listed by a table scan (demo). Nothing reads `ApplyGuardrail`'s real response shape yet. The role lookup, `wiring.build`, the Step Functions start and AgentCore hosting have never run against AWS.


## Implementation notes (Phase 6, evaluation)
- **Status.** Applied and tested in one sandbox with synthetic data. The earlier "never run against AWS" gaps (role lookup, `wiring.build`, the Step Functions start, AgentCore hosting, `ApplyGuardrail`'s response shape, the MCP gateway) were first exercised by the sandbox runs and are covered by the release smoke test `scripts/release/e_investigation.py`. Per-investigation cost is not measured.
- **Smoke test areas.** `patient`, `eval`, `review`, `workflow`, `safety` (E10 on both entry points and E14), and the opt-in `gold`. Fresh tasks each run under a tenant `eval-<run>`; review decisions use the operator's own sign-in on eval tasks only.
- **Gold set.** `journey/careconnect-health/evals/e-investigation-gold.yaml`, 17 cases, each a fresh task under its own made-up subject key. Final runs, 3 per case: Haiku 4.5 51/51, Sonnet 4.6 51/51 (model answer right, no give-ups). The first run scored 21/51. Fixes that got it there: see tasks.md Phase 6.
- **Labels.** `t06_later_correction_withdraws_the_entry` (p2) is `supports_false`, matching gold case `g10`.
- **Still open.** Lexical search only. No OCR. No module 09 reviewer panel. 17 synthetic cases don't show real-world safety.
