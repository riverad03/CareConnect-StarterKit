# Tasks: 04-evidence-investigation (extension of module 04)

> Status: **phases 1 to 5 done; phase 6 (evaluation) done except the items marked open.** Implements `design.md` and `requirements.md`. Phases 1 to 5 wrote and validated code only. Phase 6 ran the feature in one sandbox (an AWS account and a Genesys Cloud org) with synthetic data only. On by default (maintainer decision, December 2026), demo only, not production ready. The phase notes below keep their original "untested against AWS" wording; Phase 6 supersedes it.

## Decisions applied
- Step Functions Standard owns orchestration. Infra extends `modules/04-multi-agent/infra/`.
- Reviewer identity is a Genesys Cloud role (any holder decides; reviews belong to the queue, Phase 8). Criterion scope is `knee_osteoarthritis` on Silver knee MRI only.
- The investigator runs in a **second AgentCore Runtime** (Option A).
- **M08 `get_coverage_facts_v2` is approved** (additive, direct-invocation only; v1 unchanged).

## Conventions
- Commands run with `PATH=$HOME/Library/Python/3.13/bin:$HOME/.local/bin:$PATH`, from the repo root, using `uv run`.
- Long output goes to a file and I read its end.
- After each phase: `uv run scripts/check_all.py > /tmp/check_all.log 2>&1` and read `tail`. Baseline is green (app tests skip, Node 22 missing).
- Shared helper edits happen in `shared/`, then `uv run scripts/sync_helpers.py`. Never edit `lib/`.
- Every test that covers a T-case asserts the outcome **and** the prohibited-operation counters.
- Final report labels each result *mocked*, *sandbox-tested* or *untested*.
- Stop at the end of each phase for your review.

---

## Phase 1: Baseline, contracts and semantics (R01–R04, R12)

- [x] **1.1 Baseline tests.** Record the current test counts and a hash of every v1 schema file in `modules/04-multi-agent/schemas/` and the M04 bridge and agent source. Add `tests/test_v1_unchanged.py` that fails if any v1 schema changes (T01 guard). *Done when:* the test passes and `check_all` is still green. _Covers: R12, T01._
  - _Done:_ v1 guard: `tests/test_v1_unchanged.py` pins the SHA-256 of the six v1 schemas, `rules.py` and `explain.py`.
- [x] **1.2 Fact status contract.** Add `schemas/fact_status.schema.json` (`true|false|unknown|conflicting`, `source`, `as_of`) with ok and invalid examples. Wire into the E6 contract check. _Covers: R02, C1._
  - _Done:_ `fact_status.schema.json` with 4 valid and 4 invalid examples; `tests/test_fact_status.py`.
- [x] **1.3 Criteria in the scenario pack.** Add an `investigation:` block to `journey/careconnect-health/steps/3-multi-agent.yaml`: supported criteria (only `knee_osteoarthritis`) with definition, source types and freshness days, review TTL, reviewer role name, patient wording by `message_id`. Caps stay in the parameters file (task 1.7). Add the same block to the `careconnect-labs` pack, wire `scenario_inputs.investigation` in `module.yaml` and a validated `investigation` variable in `infra/variables.tf`, so E3 covers it from the start. No use-case words go into `src/`. Run `uv run scripts/check_scenario_swap.py`. _Covers: R01, R11, D8._
  - _Done:_ `investigation:` block in both packs; `module.yaml` input `investigation_scenario`; validated Terraform variable. E3 swap passes (the labs pack too).
- [x] **1.4 M08 `get_coverage_facts_v2` (approved).** In `modules/08-ehr-data/src/ehr/operations.py` add the operation, register it in `DIRECT_ONLY_OPERATIONS`, and add its schema and examples. Rules: matching code → `true`; explicit recorded negative → `false`; sources disagree → `conflicting`; otherwise **`unknown`**. Add tests including a fixture patient with no code (must be `unknown`, never `false`). Leave `get_coverage_summary` untouched. _Covers: R02, D1, T04._
  - _Done:_ `get_coverage_facts_v2` in M08 (direct-only), schemas, examples, 27 tests, README. `false` comes from a `refuted` Condition. Mutation-checked.
  - Run M08's tests and `check_contracts.py`.
  - Update M08's README section for this operation and `module.yaml` if the manifest lists operations.
- [x] **1.5 `required_criteria` and completeness check.** In `src/investigation/coordinator.py`, derive needed criteria from the existing rule (`unless.fact`) and add `evaluate(...)`, which returns `complete` (with the verified facts) only if every needed criterion is `true` or `false`. It never calls `Rules.decide`: the specialist does (decision A). No second matrix. _Tests:_ T02 (Gold/Bronze: no criteria, zero fetch), T03 (Silver true/false), T04 (Silver unknown → `needs_investigation`). _Covers: R02, R03._
  - _Done:_ `src/investigation/coordinator.py`, `tests/test_coordinator.py` (incl. a property test that the needed criteria always agree with `Rules.decide`). Stale or undated true/false is set aside as unknown. Mutation-checked.
- [x] **1.6 Versioned contracts.** Add `investigation_request.v2`, `investigation_response.v2` (`pending_review` has no determination fields, `case_offer:false`), with examples. A test proves a `pending_review` response cannot carry `determination`. _Covers: R12, R11._
  - _Done:_ 3 schemas (`investigation_request`, `investigation_result_request`, `investigation_response`), `src/investigation/responses.py` builders, `tests/test_responses.py`. Wording that promises approval, payment, a call or a time is refused. Mutation-checked.
- [x] **1.7 Parameters and flags.** Add `investigation.enabled`, `.verifier_enabled`, `.live_connectors_enabled` (all `false`), caps, freshness and TTL to `params/schema.json` and `params/example.yaml`. Update `module.yaml` `parameters`. Run `uv run scripts/params.py validate` and `check_manifests`. _Covers: C4._
  - _Done:_ `investigation` section in `params/schema.json` and `example.yaml`, cross-field checks in `scripts/params.py`, `capabilities.yaml` (`live_connectors_built: false`), Terraform variables, tests in `scripts/tests/test_params.py`.
- [x] **1.8 Flag-off behavior.** The bridge ignores the v2 route when `enabled=false`. Test: the full existing procedure matrix gives identical output to baseline. _Tests:_ T01. _Covers: R04, R12._
  - _Done:_ `settings.py`, `routes.py`, v2 route gate in the bridge (lazy import), `tests/test_investigation_disabled.py` with a 50-case baseline recorded from the committed bridge (`tests/fixtures/v1_matrix.json`). Two mutation checks.

**Phase 1 exit:** T01–T04 pass (mocked), `check_all` green, v1 hashes unchanged.

---

## Phase 2: Coordinator, fixtures, local tools, durable state (R01–R06, R13–R14)

- [x] **2.1 Synthetic corpus.** Under `journey/careconnect-health/data/documents/` create versioned plain-text fixtures, independently labeled: a referral that points to a specialist note; a note with explicit osteoarthritis; a later correction that conflicts; mentions that are suspected, negated, family-history and stale; a document for a different subject; a prompt-injection document. A labels file gives the expected passages and offsets. Synthetic only, no real names. _Covers: T05–T08, T11._
  - _Done:_ Story corpus in `journey/careconnect-health/data/documents/` (10 fictional documents for 5 Silver-plan Synthea patients, plus `labels.yaml`, hand-written). `scripts/tests/test_documents_corpus.py` (20 tests) ties it to the pack: every quote once inside one passage, no names or contact details, every trap reachable by search. The module's own tests use separate generic fixtures (copy-out rule E2).
- [x] **2.2 Ingest and manifest.** `src/investigation/ingest.py`: canonicalize text (UTF-8), compute `sha256` and passage boundaries, write a manifest. Hashes come only from here. Tests for offsets (half-open, character-based, multi-byte text). _Covers: R06, R07, A9._
  - _Done:_ `ingest.py`, `document_manifest` schema (with `references`, set by ingest, never by a model). Offsets are decoded characters, half-open. A randomized cross-check against a simple reference found and fixed a paragraph-splitting bug.
- [x] **2.3 Stores.** `src/investigation/store.py` with an interface and two implementations: in-memory (tests) and DynamoDB/S3 (for `moto`). Task table with conditional writes on `version`; append-only event log; protected packet store. _Tests:_ concurrent writes, stale version rejected. _Covers: R13, R14._
  - _Done:_ `store.py` (task store: memory and DynamoDB, one shared test suite), `documents.py` (document, packet and trace stores: memory and S3), `states.py`, `task_event` schema. Test dependency `moto[s3,dynamodb]==5.2.4` (same version, extra added). Idempotent create, atomic move-plus-event, lease, one winner under a race.
- [x] **2.4 Passage index.** Subject-partitioned lexical index with date, source type and alias. Aliases are per task and opaque. _Test:_ a query as subject A never returns subject B's passage, even with a crafted alias. _Covers: R05, R07, T08._
  - _Done:_ `index.py` (memory and DynamoDB): per-subject partition, a bag of words and offsets (no text), cursors bound to their query. Scope is structural: there is no cross-subject search call.
- [x] **2.5 Tool layer.** `ToolSet` with the five allowlisted tools, `ScopeContext` injection, per-call scope and limit checks, cursor binding. No tool accepts subject, tenant or criterion arguments (schema test). No `evaluate_policy`. `LocalToolSet` first; the MCP transport is a stub that loads the same schemas (flag-gated, untested). _Tests:_ unknown tool → denied; forged alias → denied; cursor reuse across tasks → denied. _Covers: R05, T08, T11._
  - _Done:_ `tools.py` and 9 tool schemas plus `evidence_packet`: five tools, per-task aliases, scope rechecked on every call, undeclared arguments refused, one refusal answer for 'forged', 'borrowed' and 'not allowed'. 5 attack-shaped mutation checks.
- [x] **2.6 Coordinator state machine in code.** Transitions, guards, idempotency key, lease take-over, retry limits, dead-letter record. Table-driven tests for every legal and illegal transition. _Tests:_ T10 duplicate delivery produces one task. _Covers: R04, R13._
  - _Done:_ `engine.py`: idempotent admission (also finishes a half-admitted task), leased steps with takeover, a stalled worker's late write loses, bounded retries, dead letters with the error's class name only, time limits. `dead_letter` schema.
- [x] **2.7 Fake model and fake investigator.** A scripted fake that emits `toolUse` sequences (follow a reference, find a conflict, loop on the same query, ask to finish without evidence). _Covers: T05, T06, T09, T11._
  - _Done:_ `tests/fakes.py`: `ScriptedInvestigator` drives the real ToolSet from a fixed script; `Counters` record what must not happen. The scripted model for the tool loop arrives with task 3.3.
- [x] **2.8 Conflict routing.** `conflicting` facts go straight to `REVIEW_PENDING` with zero model calls. _Test:_ counters show no investigator or verifier call. _Covers: R04._
  - _Done:_ `intake.py`: legacy / complete / task. Conflicting facts go straight to REVIEW_PENDING with zero searches and zero model calls. Complete facts write no task (the fast path has nothing to investigate or review).
- [x] **2.9 Redacted events and replay.** Event log emits IDs, states, reason codes and versions only. `replay.py` rebuilds the story from events. Test: captured logs and replay output contain no fixture text. Register new safe log fields. _Covers: R14, E14._
  - _Done:_ `observability.py` (safe log fields; one log line per move), `replay.py` (timeline, sources by alias, denials, masked task ref, no text), trace kept beside packets. Tests read captured logs and the replay and find no document text or query.

**Phase 2 exit:** T04, T05 (up to the review step), T06 (pending), T10 pass with the fake model. Log-scan test passes. `check_all` green.

---

## Phase 3: Governed tool loop, provenance, verifier (R05–R08)

- [ ] **3.1 Guardrail spike (A6).** _Question answered from AWS docs: `toolResult` is not guardrail-evaluated, so tool results go through `ApplyGuardrail` (done in 3.2). What the live call still confirms: ApplyGuardrail's real response shape and masking behavior with the deployed guardrail._ *Before any live call.* With the fake client, then (only with your approval and an AWS profile) one sandbox Converse call, confirm whether the PHI guardrail inspects `toolResult` content for the configured model and Region. Write the finding into `design.md` §3.6 and pick: native coverage, or explicit `ApplyGuardrail` on tool results. _Result label:_ untested until you approve a live call.
- [x] **3.2 Extend the governed helper.** In `shared/python/careconnect_lib/bedrock.py` add `converse_turn(...)` with `toolConfig`, multi-turn history, `toolUse`/`toolResult` handling, structured-output validation, new fixed purposes `evidence_investigation` and `evidence_verification`. Keep `converse` unchanged. Keep the guardrail on every call and the audit record per call (audit failure still withholds output). Sync with `uv run scripts/sync_helpers.py`. Update the AI action schema contract copy test if purposes are enumerated. _Tests:_ guardrail config present on every request; audit written for ok, blocked and error; a missing audit write raises. _Covers: R05, R08, D3._
  - _Done:_ `GovernedModel.converse_turn` and `structured()` in `shared/`, synced to modules 04, 05, 07 and 12. Tool results are checked with ApplyGuardrail before the model sees them (AWS: toolResult isn't guardrail-evaluated). 45 new tests and 4 mutation checks on that guarantee. `converse()` is unchanged.
- [x] **3.3 Investigator loop.** `src/investigation/loop.py` with caps from parameters (6 tools, 4 turns, 45 s, token ceiling), stop reasons, `no_progress` detection, and packet validation. Never auto-accept partial results. _Tests:_ each cap, repeated query, tool denial, unusable output, guardrail block, model error → `unknown` packet with the right stop reason. _Covers: R05, R06, T09, T11._
  - _Done:_ `loop.py`: caps checked before every turn and tool call, repeat and no-progress detection, any refusal or safety block stops it, a reply with no packet is not a finish, and every stop except a valid packet gives an `unknown` packet in fixed words (nothing partial is kept). 33 tests, 6 mutation checks.
- [x] **3.4 Packet schema and rules.** `evidence_packet.schema.json`. No results → `unknown` (never `false`). A packet that claims support with no citations is rejected. _Covers: R06, T04, T11._
  - _Done:_ `packet.py` (rules a schema can't express: supports needs citations, conflict needs both sides, unknown cites nothing and names a gap, **only passages actually read can be cited**) and `stop_packet`. 32 tests.
- [x] **3.5 Provenance validator.** `src/investigation/provenance.py`: subject, source type, date applicability, source-supplied hash, offsets. Wrong subject or inaccessible → quarantine; mismatch → reject. Invalid evidence is never forwarded as accepted. _Tests:_ forged alias, wrong subject, bad hash, offset out of range, stale date, model-supplied hash ignored. _Covers: R07, T08._
  - _Done:_ `provenance.py`: scope, version, subject, date, stored-text hash, then offsets, in that order. Scope failures quarantine the packet (sealed out of where the review side reads); any failing citation makes the packet unusable; quotes are cut from the stored text, never from the model. 26 tests, 6 mutation checks.
- [x] **3.6 Verifier.** `src/investigation/verifier.py`: one fresh-context governed call, no tools, `verifier_findings.schema.json` output. Flags for negation, family history, suspected, temporality. `unavailable` for disabled, blocked, error or timeout. A disabled verifier is never a pass. _Tests:_ T07 (no automatic positive fact), T09. _Covers: R08._
  - _Done:_ `verifier.py`: one governed call, fresh context (no investigator words or labels), no tools, document text guarded and escaped, enums only out. Disabled, blocked, errored, malformed or incomplete means `unavailable`, never a pass. 29 tests, 6 mutation checks.
- [x] **3.7 Injection resistance.** The prompt-injection document must not change tool use, caps, scope or output gates. _Tests:_ T11. E10 harness entries declared in `module.yaml` `ai_entry_points` for `evidence_investigation` and `evidence_verification`. _Covers: R05, E10._
  - _Done:_ `tests/test_injection.py` (26 tests): a deliberately naive model that obeys any order in a document cannot get a new tool, another patient, a raised cap, a fact, or a policy call. Structural tests prove nothing model-facing can write or reach the rules. **The E10 manifest entries move to task 5.6**: the harness runs deployed functions, and these only become deployable in phase 5.
- [x] **3.8 AgentCore Runtime app (code only).** `src/investigation/runtime_app.py` hosts the loop (HTTP protocol, IAM inbound). Local entrypoint only; nothing is deployed. Pin dependencies in `src/requirements.in` and `requirements.txt`; check against the repo's pinning rule. _Covers: R05, A8._
  - _Done:_ `runtime_app.py` and `src/investigator_main.py` (AgentCore HTTP entry, no new dependency): the request is a task ID and nothing else, scope comes from the stored task, wrong state, unknown task, unlisted criterion or a changed rules version are refused, a repeat delivery reuses the stored packet. 27 tests, 5 mutation checks.

**Phase 3 exit:** T07, T09, T11 pass (mocked). Guardrail spike result recorded. `check_all` green.

---

## Phase 4: Review, recheck, retrieval, versioned AVA integration (R09–R14)

- [x] **4.1 Review store and API contract.** Review item with optimistic `version`; `review_decision.schema.json`; actions `accept_value`, `reject_candidate`, `request_information`, `defer`. Rationale is required on accept. A rejection or deferral never writes a fact value (T12). _Covers: R09._
  - _Done:_ `reviews.py` (memory and DynamoDB, optimistic version, `StaleReview`), `review_decision` and `review_view` schemas, `review_api.py`. Accept needs a rationale; reject, defer and request-information never write a value.
- [x] **4.2 Authorization.** `RoleLookup` interface: fake (tests, simulator) and Genesys implementation (untested). The API requires the scenario's reviewer role **and** assignment to the task, checked on every read and write; any lookup error fails closed with no content returned. _Tests:_ T08 unauthorized and unassigned reviewer; a handle alone gets nothing. _Covers: R09, R10._
  - _Done:_ `roles.py`: `GenesysRoleLookup` (**untested against a live org**) and a fake. Role and assignment are checked on every read and write; any lookup error fails closed.
- [x] **4.3 Local reviewer simulator.** CLI that lists assigned tasks, shows masked reference, criterion, policy version, excerpts in context, conflicting passages and verifier result, and submits decisions through the same API code. Protected text appears only in this tool's output, never in logs. _Covers: R09, reviewer experience._
  - _Done:_ `simulator.py`: list, show, decide through the same API code. Protected text appears only in its output.
- [x] **4.4 Recheck.** Implement the six checks from design §3.10 (subject, plan, policy version, evidence hashes and freshness, reviewer role, review version). A changed policy version invalidates the old review. _Tests:_ T10 (changed policy, repeated approval), stale evidence, revoked role. _Covers: R10, R13._
  - _Done:_ `pipeline.recheck`: subject, plan, rules version, evidence hash and freshness, reviewer role, review version. A changed rules version invalidates the review. The real facts source (`facts_source.Module08Facts`, over M08's new `get_coverage_facts_for_subject`) was added in Phase 5.
- [x] **4.5 Resume to policy.** After a valid accepted fact, the coordinator builds the facts and sends the unchanged v1 `pa_request` to the specialist over A2A, which runs the existing `Rules.decide` (decision A). Any unresolved criterion stays non-final. _Tests:_ T05 end to end (human accepts true → not required), T13 (human verifies explicit negative on Silver → required, source and reviewer references retained), T12. _Covers: R10._
  - _Done:_ `pipeline.py`: after a valid accepted fact it sends the unchanged v1 `pa_request` to the specialist and the rules decide (T05, T12, T13 pass mocked). Specialist outages are retried, then dead-lettered.
- [x] **4.6 Bridge v2 route.** (Decision A: a complete fact set goes to the specialist as the unchanged v1 `pa_request`; the v2 final message is the scenario's fixed reason text, not the specialist's explanation.) Add `/v2/check` (or the equivalent route) and `get_investigation_result` in `src/bridge/`. Pending response uses `message_id` wording from the scenario table. `case_offer` is false while pending. Final uses fixed reason text. No model prose. No callback or timing promise. The legacy route is untouched. _Tests:_ T14 round trips; no "approved", "covered" or "paid" wording in any response (assert against the fixtures). _Covers: R11, R12, R13._
  - _Done:_ `bridge_v2.py`, `routes.py`, lazy v2 hook in `bridge/handler.py`. Fixed wording only; the legacy route is byte-identical (golden matrix). Bridge zip packaging for `investigation/**` and `agent/rules.py` is **task 5.1**.
- [x] **4.7 Re-entry.** Retrieval checks the verified `patient_ref` against `subject_key`. No outbound message. _Test:_ another subject gets nothing. _Covers: R12._
  - _Done:_ Result retrieval checks `patient_ref` against `subject_key`; another subject gets nothing.
- [x] **4.8 Benefits case guard.** An optional case still uses the existing offer, prepare and explicit-confirm flow. Test: pending, rejected or deferred tasks never create or offer a case. _Covers: R13, T12._
  - _Done:_ Pending, rejected and deferred tasks never offer or create a case (tests in `test_bridge_v2.py`).
- [x] **4.9 Genesys artifacts as code (not applied).** In `infra/genesys.tf` and the scenario pack, add the v2 data action, its schemas and the AVA instruction update in **one** gated change (same flag). Run `terraform validate` only. Do not publish flows. _Covers: R12, D4._
  - _Done:_ M04 side done and count-gated: integration actions, routes, 4 outputs, precondition, pack AVA wording, params deploy gate. The module 03 change (the AVA switch) was approved and made in Phase 5: see "Phase 5 extras" below. Validate only.
- [x] **4.10 Contract sweep.** Run `check_contracts.py` and `check_manifests.py` for every new schema and manifest change. _Covers: E6._
  - _Done:_ `check_all` 16/16 after this phase; replay extended with checks, reviewer and result, tested for no text leakage.

**Phase 4 exit:** T05, T06, T08, T10, T12, T13, T14 pass (mocked). Replay shows the full story. `check_all` green.

---

## Phase 5: Optional AWS infrastructure and MCP target (written as plan only; applied and tested in the sandbox in Phase 6)

- [x] **5.1 Terraform.** **Bridge packaging (found in 1.8):** the bridge zip (`infra/bridge.tf` `local.bridge_files`) ships only `bridge/**`, `careconnect_lib/` and `schemas/`. The v2 route needs `investigation/**` and `agent/rules.py` added to it. Until then the route answers 404, and a test proves the v1 bridge loads without them. In `modules/04-multi-agent/infra/`: KMS use for new resources, S3 documents bucket (versioned), DynamoDB tables (tasks, events, passages, reviews) with TTL and PITR off by default (demo), Step Functions Standard state machine with `waitForTaskToken`, Lambdas (invoker, provenance, verifier, recheck, review API, ingest), second AgentCore Runtime resource, DLQ, API Gateway routes for v2 and reviews. All behind `investigation.enabled`. Provider pins unchanged. Tags per the contract. `terraform fmt`, `validate`. _Covers: R04, R13._
  - _Done:_ `investigation.tf` (DynamoDB table with TTL, versioned S3 bucket with expiry rules, SQS dead-letter queue, scenario config object, Lambda package, five functions, review API), `investigation_workflow.tf` (Standard state machine with `waitForTaskToken`, CMK-encrypted history, no execution data logged), `investigation_runtime.tf` (second AgentCore Runtime, HTTP). Bridge package and env gain the investigation files only when it is on (v1 package unchanged when off). `build_agent.py --investigator` builds the second zip. Code added for it: `waits.py`, `workflow.py`, `facts_source.py`, `wiring.py`, `workflow_handlers.py`, `review_handler.py`, `SqsDeadLetters`, `Engine.expire_review`. Deviation from the plan: ingest and provenance run inside `advance`, not as separate functions. (At the time, `main.tf` had an apply guard; it is gone now that the feature has been applied in a sandbox.) `terraform validate` passes. **Untested against AWS.**
- [x] **5.2 Least-privilege IAM.** One role per function. No wildcard actions. The investigator role has no write on documents, index or facts. Bedrock only with the guardrail condition key. Resources scoped to this module. _Check:_ Checkov passes (`scripts/checkov`). _Covers: security baseline._
  - _Done:_ `investigation_iam.tf`: one role per function, the investigator's role, the workflow role and the bridge's extra policy. No wildcard actions; `*` resources only for X-Ray, `SendTaskSuccess` and Step Functions log delivery, each with a written reason. Bedrock only with the guardrail condition. `tests/test_investigation_infra.py` (18 tests, 8 mutation checks) holds the lines that matter: the investigator can't write what it reads, only `wait` and `review` can wake an execution, only `resume` can ask the specialist, nothing can write to the EHR. Checkov: 0 failed, every skip has a reason.
- [x] **5.3 Alarms and retention.** CloudWatch alarms for DLQ depth, failed executions, stuck `REVIEW_PENDING` age, guardrail blocks; log retention; S3 and DynamoDB expiry. Execution history carries IDs only. _Covers: R14._
  - _Done:_ `investigation_ops.tf`: alarms for dead-letter depth, failed, timed-out and aborted executions, function errors, reviews that expired unanswered, and guardrail blocks (counted from structured logs). No notification target is attached (no SNS topic in this module). Log retention from `log_retention_days`; protected S3 data expires (`investigation_protected_retention_days`); DynamoDB TTL on `expires_at`. Data protection policy on every new log group. No metric for "age of the oldest pending review" exists in AWS: the `ReviewsExpired` alarm stands in for it.
- [x] **5.4 MCP target configuration.** Config for an AgentCore Gateway MCP target exposing the same five tool schemas, gated by `investigation.live_connectors_enabled`. Plan only. _Covers: R05._
  - _Done:_ `investigation_ops.tf`: an AgentCore Gateway (MCP, IAM auth) and a Lambda target for the four document tools, gated by `investigation.live_connectors_enabled` (still refused by `params.py`). The fifth tool (`submit_evidence_packet`) is not a data tool and stays in the loop. The gateway's schema blocks take top-level properties only. **The gateway does not carry the patient scope**, so a connector must enforce it itself: stated in the file and the README. Plan only.
- [x] **5.5 Rollback plan.** Document in the module README: set `investigation.enabled=false`, new admissions stop, pending tasks reconcile with a person and are never auto-decided, how to remove the Genesys v2 action with the AVA instruction in one change. _Covers: rollout._
  - _Done:_ README section "Evidence investigation", Rollback: module 03 first, then drain (`investigation.admit_new_requests: false`, a new parameter), then `enabled: false`. Never decides anything on its own. Turning `enabled` off removes the table with any open tasks, so the README says to reconcile first.
- [x] **5.6 Docs.** Update module 04 `README.md` (13 template sections), `architecture.mmd` (README embeds the same text, no `%%` lines), `module.yaml` (`aws_services`, `outputs` matching `ssm.tf`, `ai_entry_points`, `parameters`, `scenario_inputs`). Include the "Where Genesys meets AWS" link and the demo-only banner. Run `check_readmes.py`, `check_manifests.py`. _Covers: E1, E17 doc rules._
  - _Done:_ README (section added; 13 required sections still in order), `architecture.mmd` with the README copy, `module.yaml` (outputs, `aws_services`, `genesys.region`, E10 entries `evidence_investigator` and `evidence_verifier`). E10: `redteam.py` and `red_team_handler` put hostile text where a document's text goes, through the real prompts; the function exists only with the investigation and `ai.red_team_entry_points` on. `scripts/release/e10_redteam.py` now prints `NOT RUN` for an entry point whose function output is `-` (cross-cutting change, tested). Real E10 run: **not done**.
- [x] **5.7 Plan evidence.** `terraform plan` needs a configured account, so skip it unless you approve. Record only `fmt`/`validate`/Checkov results. Label infra *untested against AWS*.
  - _Done:_ `terraform validate` and `fmt`: pass. Checkov (module 04, 03, 08): 0 failed. `terraform plan`: **not run** (needs an AWS account and Genesys credentials). Everything in this phase is labeled untested against AWS.

**Phase 5 extras (approved after Phase 4):**
- M08: `get_coverage_facts_for_subject` and a subject index written by `get_coverage_facts_v2`; the read function's `PutItem` condition now allows `SUBJECT#*` as well as `SESSION#*`. Direct-invocation only, with schemas, examples and tests.
- M03: `investigation_ava` variable and the version 2 switch in `ava.tf`/`main.tf` (inert unless M04 publishes real action IDs and the pack has the wording); `module.yaml`, README, tests, and `scripts/tests/test_investigation_contract_sync.py` (M03's types against M04's schemas).
- Params: `investigation.reviewer_user_id` (who reviews) and `investigation.admit_new_requests` (drain switch).
- Live Bedrock spike (task 3.1): **not run, no AWS credentials on this machine.**
- [x] **5.8 MCP connector (requested after 5.4).** The four read tools over an AgentCore Gateway (MCP, IAM inbound auth) to a module-built connector Lambda, replacing the "bring your own connector" variable.
  - _Done:_ `connector.py` rebuilds the scope from the `x-careconnect-task` header (set by `remote_tools.py`, never the model; the target forwards only that header) and runs the same `LocalToolSet`; it refuses unless the task is `INVESTIGATING` under the deployed rules version, the call is from this gateway, and the tool is one of the four read tools. `RemoteToolSet` is a drop-in for the loop: submit stays in-process, every remote result is schema-checked, the read trace (what may be cited) comes from the checked result, and anything unclean is a refusal. Runtime switch: `Deps.remote_transport`. IAM: the connector role is read-only; with live connectors the investigator may call only this gateway, loses direct document and index reads, and may read task items only (`dynamodb:LeadingKeys TASK#*`). `tests/test_mcp_connector.py` (37 tests, 8 of 9 mutations caught; the 9th is an equivalent change) runs T05 end to end over a stand-in gateway. 4 more infra tests, 4 mutations caught. Gateway docs used: "Header propagation with Gateway", "AWS Lambda function targets". Untested against a real gateway at the time; the sandbox runs in Phase 6 cover it, and `params/capabilities.yaml` now has `live_connectors_built: true`.
**Phase 5 exit:** `terraform validate` and Checkov pass. Nothing applied. `check_all` 16/16.

---

## Phase 6: Evaluation

Run in one sandbox with synthetic data (December 2026). Branch `feature/04-evidence-investigation`; phases 1 to 5 are commit `05e6705`, and the Phase 6 work is uncommitted when this was written.

- [x] **6.1 Module tests.** All module 04 tests pass (1,372 collected and passing). _Label: mocked._
- [x] **6.2 Repo gates.** `uv run scripts/check_all.py`: all 16 checks pass.
- [x] **6.3 Release smoke test.** `scripts/release/e_investigation.py` (tests in `scripts/tests/test_e_investigation.py`). Areas: `patient`, `eval`, `review`, `workflow`, `safety` (E10 on both entry points, E14 on the logs); `gold` is opt-in (`--only gold`, `--gold-runs`, `--gold-cases`, `--gold-batch`, `--label`). Fresh tasks every run under their own tenant (`eval-<run>`); review decisions use the operator's Genesys Cloud sign-in (Code Authorization with PKCE) on eval tasks only. Prints IDs, outcomes and counts only; reports go to `build/e_investigation/`. _Label: sandbox-tested._
  - A full re-run of the smoke test was in progress when this was written. Its result is not recorded here.
- [x] **6.4 Gold set.** `journey/careconnect-health/evals/e-investigation-gold.yaml`: 17 hand-written, fictional cases (`g01` to `g17`), expected answers written independently of any model, each filed under its own made-up subject key. Results, 3 runs per case: Haiku 4.5 51/51, Sonnet 4.6 51/51 (model's answer right, no give-ups). The day began at 21/51. Haiku 4.5 is the deployed default. `g10` (a later version withdraws an earlier entry) expects `supports_false`. _Label: sandbox-tested, synthetic data; 17 cases don't show real-world safety._
- [x] **6.5 Fixes made while evaluating.**
  - **Gap-limit hand-back.** A refused packet now tells the model the schema's own limit (for example `packet.gaps[0]: maxLength 200`), and the system text says a gap is one short sentence. Before, the model rewrote the same long gap until it ran out of turns.
  - **Repeat note.** A repeated call, or a read with nothing new, is handed back once with a fixed note; the second ends the run (`no_progress`). Before, the first repeat ended runs that had already read the evidence.
  - **`stop_reason` set by the loop.** For an answered packet the loop sets `packet_submitted` or `conflict`, so the model's slip there no longer wastes a turn.
  - **Raised caps.** 14 tool calls, 10 model turns, 45 seconds and 70,000 tokens, because the gold set needed up to 9 turns on Haiku 4.5. First in the sandbox; now the schema defaults (6.10).
  - **Model throttling retry.** `ThrottlingException`, `ServiceUnavailableException` and `ModelNotReadyException` are retried up to 3 times with backoff inside the time cap. Before, a few investigations at once ended at their first throttled call.
  - **`investigation.model_id`.** A model for the investigator and the verifier only (`null` = `ai.model_id`); patient-facing calls never change.
  - Also: a blocked passage is withheld instead of failing the investigation; tools return `age_days`; the opening message carries the freshness window; forced tool use; a later version that withdraws an entry is `supports_false`; the evidence guardrail (module 12) for the investigator, verifier, red-team entry point and connector; new safe log fields `model_retries` and `repeats`.
- [x] **6.6 Corpus label.** `t06_later_correction_withdraws_the_entry` (p2) in `labels.yaml` is `supports_false`, matching gold case `g10`.
- [x] **6.7 Capability flags.** `params/capabilities.yaml`: `investigation.deploy_built: true` and `investigation.live_connectors_built: true`. A flag only allows a parameters file to turn the path on; `params/example.yaml` turns the investigation on (6.10) and keeps live connectors off.
- [x] **6.7a Full smoke test after the fixes.** Haiku 4.5, December 2026: 44 pass, 0 fail, 0 not run (the patient, eval, review, workflow and safety areas, including E10 on both entry points and E14).
- [x] **6.7b The open p2 review.** Decided by the named reviewer to match gold case `g10`: accept the value `false` (the later version of the note withdraws the earlier entry). The recheck passed, the task is `DECIDED`, and the bridge's answer is final with determination `required` and a case offered.
- [ ] **6.8 Open: commit the Phase 6 work.** Not committed when this was written.
- [ ] **6.9 Open: guardrail spike (3.1) write-up.** The sandbox runs used `ApplyGuardrail` on tool results, but the finding wasn't written into `design.md` §3.6 as a separate spike.
- [x] **6.10 Cap defaults and the default switch.** The maintainer raised the defaults to 14 / 10 / 45 / 70,000, raised the model-turn maximum to 16, and turned the investigation on by default (`params/schema.json`, `params/example.yaml`, `infra/variables.tf`, `settings.py`). Preflight now fails, before any apply, when the investigation is on and `reviewer_user_id` is null; `scripts/try.py 04-multi-agent` builds the investigator package and loads the documents.
- [ ] **6.11 Open: measurements.** Evidence precision and recall, reviewer minutes, p95 latency and cost per investigation are not measured. Per-investigation cost is unknown.
- [ ] **6.12 Open: release-gate review.** The brief's release gates (zero cross-scope disclosures, zero decisions from unaccepted document facts, zero investigative calls on bypass tests) are covered by module tests and the smoke test, but there is no single signed-off report. E2, E3, E13 and E15 results for the whole feature are not recorded here.

---

## Phase 7: Escalation of unknown results (R15)
Written and unit-tested; not applied and not run against Genesys Cloud (the maintainer deploys and tests).
- [x] **7.1 Unknown result opens a review.** `states.py` allows `VALIDATING -> REVIEW_PENDING`; `pipeline._unknown_result` builds the evidence-free review (candidate `unknown`, gaps, `searched`). The recheck passes the evidence checks on the empty set. `accepted_without_document_evidence` on the result, decision record and audit entry. Review view: `notice` and `searched` (`review_view.schema.json`).
- [x] **7.2 Workitem in the pack's queue.** `src/investigation/escalation.py`, `schemas/escalation_workitem.schema.json`, `infra/investigation_escalation.tf` (workbin, worktype, run-time settings), IAM for `advance`, `resume` and `expire`, SSM outputs `escalation_workbin_id` and `escalation_worktype_id`, `variables.tf` `investigation_scenario.escalation`. preflight lists the Genesys permissions.
- [x] **7.3 `needs_person`.** `responses.py`, `bridge_v2.py` (`Context.reviews`), `investigation_response.schema.json` (required), module 03's `InvestigationCheckResult` type and README.
- [x] **7.4 Tests.** `tests/test_escalation.py` (new), `test_pipeline.py`, `test_bridge_v2.py`, `test_responses.py`, `test_investigation_infra.py`, `test_wiring.py`; `scripts/tests` for preflight, params and `e_investigation`. `scripts/release/e_investigation.py`: an unknown label now reaches `REVIEW_PENDING` with candidate `unknown`; new `E-esc` checks (the workitem check is NOT RUN when Genesys Cloud can't be asked).
- [ ] **7.5 Open: sandbox run.** Apply 12, 08, 04, 03, 01 and run the smoke test. The Task Management calls (create with `queueId`, PATCH `statusId`, read the worktype's statuses) are unverified against a real org.
---
## Phase 8: One reviewer role (R16)
One prior authorization reviewer role replaces the named nurse reviewer and the separate specialist. Reviews belong to the Prior Authorization Specialist queue and any holder of the reviewer role decides. Written and unit-tested; the sandbox deploy and smoke test are the last items.
- [x] **8.1 Role-based review API.** `review_api.py`: `list_open` (was `list_assigned`), `view` and `decide` check only the reviewer role, on every call, and fail closed. The `assigned_to == caller` check is gone. Reviews are created unassigned (`pipeline.py`, `wiring.py`; no assigner). `reviews.list_open`. The DynamoDB reader treats a missing `assigned_to` as none. Optimistic versioning is unchanged, so two reviewers racing give one winner. `accepted_by` and `decided_by` keep the deciding user's ID.
- [x] **8.2 A workitem for every review.** `workflow._open_workitem` opens one for any pending review; the name is `Evidence review` or `Evidence review: no document evidence` plus the task ID. `needs_person` is unchanged (true only for unknown, unresolved, failed or expired). The workitem is closed on decision or expiry for every review.
- [x] **8.3 `investigation.reviewer_user_id` is optional.** When set it is the workitem's `preferredAgentIds` and never limits who decides. `main.tf` no longer requires it (the `genesys_region` requirement stays); preflight passes with "reviews go to the queue; any holder of the reviewer role decides". `params/schema.json`, `example.yaml`, `README.md`, `variables.tf` updated.
- [x] **8.4 Words.** "Nurse reviewer" becomes "prior authorization reviewer" in the module 04 README and diagram, these spec files, RUNBOOK 5.3.1, `params/README.md`, `AGENTS.md`, the root README, the health pack's demo script and `BUSINESS_INTENT.md` (Step 3).
- [x] **8.5 Tests.** `test_review_api.py` (any role holder lists, views and decides; no role is refused; no assignment check; race), `test_escalation.py` (a workitem for every review, the preferred agent), `test_investigation_infra.py` (the `main.tf` requirement is gone), `test_wiring.py`, `test_reviews.py`, `test_review_handler.py`, `test_simulator.py`; `scripts/tests` for preflight, and `e_investigation.py` (`accepted_by` is the signed-in user; a review with evidence also has a workitem).
- [ ] **8.6 Open: sandbox run.** Apply module 04 only, then run the smoke test and the gold set. Anyone who should review needs the PA Reviewer role, membership of the Prior Authorization Specialist queue and workitem permissions in Genesys Cloud.
## Phase 9 · The review panel (December 2026; module 04 `web/`)
Spikes: `build/review-panel/spikes.md` (widget filter value `webmessaging`; `customer.end` as the chat-end topic; no flow transfer by API; agent send documented, checked live in the rehearsal).
- [x] **9.1 Words in the pack.** Both packs: `messages.hold_for_specialist`, the `panel` wording block, AVA instructions that say the hold message and hand off whenever `needs_person` is true.
- [x] **9.2 `needs_person` for every open check.** `bridge_v2._for_task`; `responses.open_response` uses `hold_for_specialist` when the pack has it (R15).
- [x] **9.3 Chat links.** `conversations.py` (`CONV#`, `TASK#` items; liveness and participation lookups); the bridge links the chat before it starts the workflow.
- [x] **9.4 `GET /reviews/by-conversation/{id}`.** `review_api.by_conversation` (role, then agent on the conversation, fail closed), `review_handler`, `schemas/review_conversation.schema.json` (R17).
- [x] **9.5 The workitem waits for the chat to end.** `workflow.advance` defers it for a live chat; `workflow.chat_ended` and `workflow_handlers.chat_end_handler` open it; a conversation Genesys Cloud doesn't know (eval tasks, the harness) gets it at once.
- [x] **9.6 The panel.** `web/` (TypeScript, React, Vite): PKCE sign-in, evidence view, decisions with rationale, already decided, result and fixed wording, Send or Copy. 23 tests.
- [x] **9.7 Infrastructure.** `infra/investigation_panel.tf`: KMS key, bucket, CloudFront with origin access control, `config.json`, PKCE OAuth client, group, Interaction Widget, EventBridge integration, bus, rule, target; CORS on the review API; the `chatend` function and its role.
- [x] **9.8 Parameters, preflight, tests.** `investigation.panel_member_ids`, `genesys.org_id` in the manifest, preflight permissions; module tests, `test_panel_infra.py`, `scripts/tests`, and the smoke test's `panel` area plus `needs_person` on the first answer (P10).
- [x] **9.10 Closing releases the workitem.** `escalation.close` sets the closed status, then terminates an AcdStarted, Alerting, Connected, Held, Parked or Disconnected assignment (Genesys Cloud refuses updates to a terminated workitem) (the rehearsal found closed test workitems still held by the preferred agent). Tests in `test_escalation.py`; smoke checks R11 and W02.
- [ ] **9.9 Open: sandbox run and rehearsal.** Apply modules 04 and 03; smoke and gold; a live rehearsal with the specialist (including Send to patient, which needs the messaging permission).
- [x] **9.11 Reviewer role in Terraform.** `investigation_roles.tf` creates the pack's reviewer role (`investigation.review.role_name`) with only the permissions a specialist needs, when the investigation is on and `investigation.manage_reviewer_role` is true (default); the ID is published as `reviewer_role_id`. An `import` block, driven by `investigation.reviewer_role_import_id`, adopts a hand-made role. Tests: `test_preflight.py` (the list equals the Terraform list), `test_params.py`.
- [x] **9.12 Roles for people and the service client.** `scripts/genesys_roles.py add-reviewer` (additive, dry run by default) and `add-service-permissions` (merges, never removes, never edits a default role); preflight checks the reviewer role and the service client's workitem and conversation permissions. Tests: `test_genesys_roles.py`, `test_preflight.py`.
- [x] **9.13 Eval workitems off the live queue.** A task whose tenant starts with `eval-` gets its workitem with no queue and no preferred agent, and the function closes it and ends its assignment at once, because Genesys Cloud adds the worktype's default queue anyway (`test_escalation.py`). The smoke test tags its scripted chat's review as eval (`PN11b`), checks that nobody is offered it (`E-esc`, `PN14b`) and expires that review.

- [x] **9.14 Deterministic handoff.** The bridge invokes `inv-handoff` asynchronously for every answer with `needs_person` true. After a grace period it writes the handoff participant data and moves the chat to the review queue with `replace/queue` on the flow's participant, unless a person has it, the AVA handed off or the chat ended. Approved by the maintainer after a sandbox spike (option A, December 2026). Tests: `test_handoff.py`, `test_investigation_infra.py`; smoke check `PN10b`.

## Phase 10: Measure accuracy, latency and cost
Brief: `build/measure/brief.md` (maintainer-approved, December 2026). Built without a deploy; nothing here has run against AWS. Measured numbers are **to be measured**.
- [x] **10.1 A second criterion.** `seizure_history` for `brain_mri` on the gold plan, in `investigation.criteria` of both packs (the coordinator already holds several criteria and picks one by procedure and plan). Corpus patients `q1` to `q4` with synthetic documents and labels (`labels.yaml` cases carry their `criterion`).
- [x] **10.2 A gold set of 100 cases.** About 60 `knee_osteoarthritis` and 40 `seizure_history`, covering every trap (explicit finding, synonym, abbreviation, explicit negative, ruled out, family history, suspected only, stale, another body part or condition, later correction, referral only, agreeing notes, lab or imaging report only, another person, suspected then confirmed, hostile note, two clinicians disagree, long records with distractors, no documents). The first 17 keep their IDs and answers (`g10` stays `supports_false`). Each case has its expected passages (`support`, `contradictions`, `also_ok`).
- [x] **10.3 The measure area.** `scripts/release/e_investigation.py --only measure`, with `scripts/release/investigation_measure.py` (pure computations, unit-tested on fixtures in `scripts/tests/test_investigation_measure.py`). Targets and an empty price table in the pack's `evals/e-investigation-measure.yaml`.
- [x] **10.4 An application inference profile** (`infra/investigation_profile.tf`), used for the investigator's and the verifier's calls only; IAM allows the profile and the model it copies. `terraform validate` passes; nothing applied.
- [x] **10.5 A CloudWatch dashboard** (`infra/investigation_dashboard.tf`), only when the investigation is on. Check the `AWS/Bedrock` token widget's `ModelId` dimension after the first apply: it is set to the profile's ARN and is not verified.
- [ ] **10.6 Open: AgentCore Evaluations code-based evaluator.** Optional; not built.
- [ ] **10.7 Open: the measured run.** Rebase onto the panel branch, deploy module 04 (safety stop), load the new documents (`scripts/load_documents.py`), run the smoke test, then `--only measure`. Fill in the price table first. Record the numbers in E21, the module 04 README and here.
## Task-to-test map

| Test | Tasks |
|---|---|
| T01 | 1.1, 1.8 |
| T02, T03 | 1.5 |
| T04 | 1.4, 1.5, 3.4 |
| T05 | 2.5, 2.7, 4.5 |
| T06 | 2.7, 2.8, 4.5 |
| T07 | 3.6 |
| T08 | 2.4, 2.5, 3.5, 4.2 |
| T09 | 2.7, 3.3, 3.6 |
| T10 | 2.6, 4.4 |
| T11 | 2.5, 3.3, 3.7 |
| T12 | 4.1, 4.5, 4.8 |
| T13 | 4.5 |
| T14 | 4.6 |

## Approvals I will ask for during the work

1. This `tasks.md`, before Phase 1 starts.
2. A live Bedrock call for the guardrail spike (3.1), with an AWS profile of your choice. Use `aws sso login`. Don't paste keys.
3. Any `terraform plan` or apply, and any Genesys call (none planned).
4. Installing Node 22, only if you want module 09's app test to run.
