# Evidence investigation: personas (December 2026)
Who sees, hears, does and can't do what in module 04's evidence investigation for prior authorization, step by step, and what the system guarantees each of them.
Demo only, not production ready, not HIPAA compliant as delivered. Synthetic data only. Nothing here is a diagnosis or clinical advice. AI findings are labeled AI-generated.
Sources: [requirements.md](requirements.md) (R01 to R17), [design.md](design.md), [architecture.md](architecture.md), module 04's README, `scripts/release/e_investigation.py` in this branch.
Status words: **built** means in the code and tests. **being built** means on another branch or not merged yet. **not exercised** means no automated check runs it today (Section 9 has the table).

## 0. The steps

| Step | What happens |
|---|---|
| S1 | The patient asks in web chat whether a procedure needs prior authorization. The AVA verifies them and calls the version 2 tool. |
| S2 | The bridge reads the structured facts from module 08. If every fact is known, the unchanged rules answer at once (the fast path). |
| S3 | A needed fact is `unknown`. The bridge opens a task and answers `pending_review` with `needs_person = true`. The AVA says the hold wording and hands off to the Prior Authorization Specialist queue. |
| S4 | The investigator searches the patient's synthetic documents for that one criterion and submits an evidence packet. |
| S5 | Provenance checks every citation. The optional verifier gives an enum. |
| S6 | A review is created, unassigned, for the queue. Evidence or no evidence. |
| S7 | The specialist accepts the chat. The review panel (being built) shows the review. |
| S8 | The specialist decides: accept true, accept false, reject, more information, or defer. |
| S9 | The recheck runs, then the unchanged rules decide. |
| S10 | The patient gets the result in the chat, in fixed wording. |
| S11 | The chat ends with no decision. A workitem is opened in the same queue. |
| S12 | Nobody decides within 72 hours. The task expires. |
| S13 | An operator deploys, tunes, tests, measures, rolls back and drains. |

## 1. The patient (web chat)

The patient is a synthetic person in a web messaging chat. They never see the investigation, the panel or the reviewer.

**What they see and hear, by outcome**
- **Answered at once (S2).** The record has every fact. The AVA says the rules' answer: prior authorization is required, or not required. If it is required, the AVA may offer to open a benefits case, only after the patient says yes and confirms (R13).
- **Documents need review (S3).** The AVA says the pack's fixed hold wording: documents need review, please hold while it connects them with a prior authorization specialist. It then hands the chat to the Prior Authorization Specialist queue (`request_handoff`, category `prior_auth_review`).
- **The result from the specialist (S10).** The specialist sends the pack's fixed result wording into the chat, or the patient gets it by copy and paste from the specialist. The specialist then asks whether there is anything else. The AVA can't take the chat back (Genesys Cloud can transfer a chat to a user or queue, not to an Architect flow).
- **Can't confirm.** The wording is "We can't confirm right now whether prior authorization is required." It covers an unresolved, failed or expired task, and a reviewer who rejected the evidence.
- **More information needed.** The wording is "We need more documentation before we can confirm whether prior authorization is required." It follows a reviewer's "more information" decision.
- **Expiry (S12).** An open review nobody decides in 72 hours (`review.ttl_hours`) ends as `EXPIRED`. That is not an answer. The patient hears "can't confirm".

**What they do.** Ask. Ask again about the same check (the AVA uses `get_investigation_result` with the task ID it was given). Confirm or decline a benefits case.

**What they are never told.** That a procedure is approved. That it is covered or paid for. That someone will call back. Any time or date. Any document content, finding or clinical detail. Whose decision it was.

**What they can't do.** See or choose evidence. Ask for another patient's check: a made-up task ID or someone else's task answers `not_found`. Change a record without explicit confirmation.

**What the system guarantees them**
- The words come from the pack's fixed messages and the decision object, never from model prose (R11).
- Only the structured fast path answers without a person. A fact read from documents never decides anything until a person accepts it (R09).
- Scope (patient, tenant, procedure, task) is set on the server. The patient can't widen it (R01).
- Unknown is never turned into "no" (R04, R06).
- Triage rules are unchanged: symptoms that match triage criteria go to a person.
- No patient values in logs, traces, dead-letter queues or execution history.

## 2. The AVA (module 03)

The AVA is the Genesys Cloud virtual agent. It has no story words in module code. Its instructions come from the scenario pack (`steps/3-multi-agent.yaml`, `ava.instructions`).

**What it sees.** The version 2 tool answers: `status` (`final`, `pending_review`, `needs_info`, `unresolved`, `not_found`, `unavailable`), a message ID with fixed wording, `task_id` when one exists, `case_offer`, and `needs_person` (a boolean on every answer).

**What it does**
- Calls `check_prior_authorization` (version 2) with the verified `patient_ref` and the procedure.
- Says the fixed message word for word, and adds nothing.
- When `needs_person` is true (every open check, and every unresolved, failed or expired task): says the hold wording, says it is connecting the patient with a prior authorization specialist, and calls `request_handoff` with category `prior_auth_review` and a short note that holds only the task ID and the procedure.
- Uses `get_investigation_result` with a task ID that an earlier answer in this conversation gave it.
- For a final answer with `case_offer`, asks first, then `prepare_case` and `confirm_change`.

**What it can't do.** Make up a task ID. Guess an answer for a pending, needs_info or unresolved status. Say approved, covered or paid. Promise a call or a time. Put symptoms or clinical details in the handoff note. Read documents. Decide. Resume the chat after the specialist has it.

**What the system guarantees it**
- `needs_person` is false for final answers, `needs_info`, `not_found` and `unavailable`. It never hides an open review.
- Every answer carries the same shape, so the instructions can rely on it. Wording problems (a promise, a determination when not final, a case offer when pending) are checked by the smoke test.
- The version 1 route and its enums are unchanged, so rollback to the version 1 check is one change in module 03.
- Genesys-hosted AVA calls use the Genesys guardrails and the AI Control Plane from the pack. The AVA gets only the fields the tool returns.

## 3. The investigator

A bounded tool loop on its own AgentCore Runtime. It proposes evidence. It decides nothing.

**What it sees.** The one unresolved criterion (the pack's trusted definition text), the task instructions and four read tools. Document text it reads is data, and every passage goes through `ApplyGuardrail` (module 12's evidence guardrail) first. Tools return a document's age in days, not its calendar date.

**What it may read.** Search, read passages, document metadata and related documents. Each is scoped to one patient, one criterion and the allowed source types, by the stored task. The model never supplies the scope. With live connectors on, reads go through the AgentCore Gateway (MCP) to the connector function.

**What it does.** Searches, reads, looks for contrary evidence and submits one packet: criterion ID, supporting and conflicting references, locators, interpretations, gaps, a stop reason. The assessment is `supports_true`, `supports_false`, `conflicting` or `unknown`. A mention alone (family history, a suspected diagnosis, a referral) is `unknown`. A later note that withdraws an entry is a correction.

**Caps (the loop stops at the first one it reaches).** Defaults: 14 tool calls, 10 model turns, 45 seconds, 70,000 tokens. Schema maximums: 20, 16, 120 s, 200,000. The loop, not the model, decides when to stop. A packet that fails the schema is handed back up to 3 times in total, naming only the field path and the rule. A repeated call is handed back once, then the second repeat ends it (`no_progress`). Model throttling is retried up to 3 times, inside the time cap. Anything else ends in an `unknown` packet in fixed words.

**Guarded document text.** A passage the guardrail blocks is withheld: counted, listed in the trace, shown to the reviewer, and the search goes on. A document that tries to give instructions is quarantined, and its task ends `UNRESOLVED` with no review.

**What it can't do.** Diagnose. Issue a determination. Write any record. Call the rules, the EHR or Step Functions. Choose scope. Follow a document's instructions. Keep a partial result.

**What the system guarantees**
- Nothing it writes is trusted until provenance resolves each citation against the original stored version (subject, source type, date, hash from the source, offsets). A forged or mismatched citation is rejected. An out-of-scope one is quarantined. Quotes are cut from stored text, not from the model's words.
- A search that finds nothing is `unknown`, never `false`.
- An `unknown` packet goes to a person. It never ends quietly.

## 4. The verifier (optional)

A separate governed model call with fresh context, on when `investigation.verifier_enabled` is true.

**What it sees.** The criterion, the candidate value and the original passages. Nothing else.

**What it returns.** Enums only: `supported`, `contradicted`, `insufficient`, `uncertain`, `unavailable`. No free text.

**What it can't do.** Decide, write, call tools, or change the candidate.

**What the system guarantees**
- Disabled, blocked or failed shows as `unavailable`. `unavailable` is never counted as a pass.
- A `supported` result does not skip the reviewer. A person accepts every document-derived fact (R09).
- The reviewer sees the verifier's value next to the evidence.

## 5. The prior authorization reviewer (the specialist)

The nurse reviewer and the Prior Authorization Specialist are one role. A reviewer is any Genesys Cloud user who holds the `CareConnect PA Reviewer` role and works the Prior Authorization Specialist queue. There is no named reviewer. Reviews are created unassigned and belong to the queue.

**Why a person decides.** BUSINESS_INTENT.md Section 10.1, *Human acceptance of document facts*, is a recorded decision. A person accepts every fact an LLM extracts from unstructured records before it can decide anything. The reviewer accepts or rejects one fact, and the unchanged rules then decide whether prior authorization is required. Structured facts keep the deterministic fast path with no person. Why: the fact is consequential, and nothing measured yet (17 synthetic cases at the time of the decision) shows extraction is accurate on real records. Narrower automation would be considered only when all of these hold:
1. Precision and recall are measured on a representative labeled set, against the payer's written requirements.
2. Live investigations are monitored online, with quality alarms.
3. Every automatically accepted fact is marked as such in the audit record.
4. An exception route still sends low-confidence, conflicting, unknown and quarantined results to a person.

It would start only in the lower-risk direction (a fact that can only make prior authorization required), never with facts that lead to "not required". The measure area and the 100-case gold set are built to supply condition 1 and are not yet run (Section 7).

**What they see**
- *The queue.* The chat in the queue (S3). If they have the panel, the review for that conversation next to it (being built, see below). For a chat that ended with no decision, a workitem in the same queue (S11). The workitem holds fixed words, the task ID, the criterion ID and the procedure ID. It holds no patient values.
- *The review view.* The criterion. The evidence: each cited passage with its source type, date and a quote cut from stored text. The contradictions: passages that point the other way. The gaps. How many passages were withheld. The verifier's status. Every AI finding carries the AI-generated label.
- *"No document evidence found."* For an unknown result the view says this, shows the gaps and which tools were searched (names and counts only), and shows no evidence.

**What they do: the decisions and what each does**

| Decision | What it does |
|---|---|
| Accept true | Records the fact as true, with a rationale. The recheck runs, then the unchanged rules decide. |
| Accept false | Records the fact as false, with a rationale. The recheck runs, then the unchanged rules decide. |
| Reject | Writes no fact value. The task ends `UNRESOLVED`. The patient hears "can't confirm". Never a negative fact. |
| More information | Writes no fact value. The task ends `NEEDS_INFO`. The patient hears the needs_info wording. |
| Defer | Writes no fact value. The task ends `UNRESOLVED` (the design's state machine treats defer like reject). The patient hears "can't confirm". |

- *Accepting on an unknown review.* The reviewer may accept a value from their own knowledge. It runs the same recheck with the evidence checks passing on the empty set. The result record, the decision record and the audit line are marked `accepted_without_document_evidence`, so nobody reads it as a finding that rests on a document.
- *The recheck.* Before the rules run, the system rechecks subject, plan, rules version, evidence hashes and freshness, the reviewer's role and the review version. A changed rules version invalidates the review and nothing is decided. Only the coordinator sends the unchanged version 1 request to the rules agent.
- *Who is recorded.* The deciding user's ID, the time, the rationale and the versions, in the decision record, the audit entry and the result record.
- *The race.* Two reviewers can decide the same review version. A conditional write lets exactly one decision count. The other gets `stale_review` (409), and the panel says "already decided".
- *The panel (being built).* Plan in `build/reviewer-role/panel-plan.md` in the main checkout. It lives in module 04's `web/` as an Interaction Widget on web chats in the queue. The reviewer signs in with Genesys Cloud (PKCE, no secret in the browser). It asks `GET /reviews/by-conversation/{conversationId}` every few seconds. After the decision it shows the result and the pack's fixed patient wording, with **Send to patient**, or **Copy wording** when the agent's own token can't send. It never writes patient words of its own. The API's CORS allows only the panel's origin. The panel is shown only to a group the module creates.
- *The command line.* A reviewer can also list, view and decide with `investigation.reviewer_login` (Code Authorization with PKCE). The smoke test uses the same sign-in.
- *Workitem.* While the chat is live there is no workitem, because the reviewer has the panel. When the patient's side ends with the review still open, a workitem is created. A review with no live chat gets one at once. The workitem closes on decision or expiry. A workitem failure never blocks the review or the answer.

**What they can't do**
- Decide without the role. The role is checked on every call and again at recheck. A failed lookup is refused (fail closed).
- Use the by-conversation route for a chat they are not an agent on. Genesys Cloud decides that with their own token.
- Decide twice, or decide a stale version.
- Change the rules, the wording or the patient's record. Send words of their own through the panel.
- Skip the recheck.

**Human-acceptance conditions for them to remember.** The AI finding is a proposal. The reviewer owns the acceptance. It is not a diagnosis, and the system never says approved or covered.

**What the system guarantees them**
- Every review that needs them is in their queue, unassigned. `needs_person` is true for every open review.
- Evidence they see is checked against stored originals. Quotes come from stored text.
- Nothing is decided on their behalf. Rejecting or deferring leaves no wrong fact behind.
- An unanswered review expires, and expiry is not an answer.

## 6. The specialist rules agent

The AgentCore agent (A2A) that holds module 04's prior authorization rules. It is unchanged by the investigation.

**What it sees.** `procedure_id`, `plan_id` and `facts`. Nothing else. It never sees a document, a passage, a packet, a rationale or a patient identifier.

**What it does.** Applies the rules to the facts and returns a determination in the version 1 schema. The rules decide, whether the facts came from module 08 or from a person's accepted fact.

**What it can't do.** Read documents, call the investigator, or accept a fact. It gets a fact only from the coordinator after a recheck.

**What the system guarantees**
- The version 1 A2A schema has no new fields.
- A fact that came from a document is submitted only after a person accepted it. If any criterion is unresolved, there is no binary answer (R10).
- The explanation for a patient goes through the PHI guardrail. The investigation's calls use the evidence guardrail (the PHI guardrail minus the topics in `governed_ai.evidence_excluded_topics`), because they read clinical documents and never talk to a patient.

## 7. The operator / builder

The person who deploys, configures, tests, measures and rolls back. They hold an AWS account and a Genesys Cloud org.

**What they see and do**
- *Parameters* (`investigation` block, `params/schema.json`): `enabled` (on by default), `admit_new_requests`, `verifier_enabled`, `model_id` (null uses `ai.model_id`; default Claude Haiku 4.5; it affects the investigator and the verifier only), `caps`, `live_connectors_enabled`, `reviewer_user_id` (optional, the workitem's preferred agent only), `panel_member_ids` (who sees the panel, not who may decide). The pack sets `review.role_name`, `review.ttl_hours` and `escalation.queue`.
- *Preflight.* `uv run scripts/preflight.py --params params/<d>.yaml --modules 12` before a demo (guardrail drift probe). Read-only plus `ApplyGuardrail` probes. Fix every fail first. Confirm `aws sts get-caller-identity` and the Genesys org match the parameters.
- *The smoke test.* `scripts/release/e_investigation.py` (Section 9). It makes eval tasks and decides reviews with the operator's own sign-in, on eval tasks only. Ask before running it.
- *The gold set.* `journey/careconnect-health/evals/e-investigation-gold.yaml`: 100 cases in this branch, across two criteria (`knee_osteoarthritis`, `seizure_history`). The second criterion is the higher-risk direction: a true fact leads to "not required". Run with `--only gold`, 3 runs by default. The earlier 17-case set scored 51 of 51 on Haiku 4.5. A pass on synthetic cases does not show it is safe or accurate on real records.
- *Measurement (built here, not yet run).* `--only measure` scores accuracy per criterion and per trap, wrong "not required" outcomes, evidence precision and recall, contradiction recall, latency at p95 and an estimated cost per investigation from a price table (`e-investigation-measure.yaml`). It writes `build/e_investigation/measure-<run>.json`. Reviewer minutes are not covered.
- *The dashboard (being built).* `infra/investigation_dashboard.tf` is in this branch and has not been applied. It is the online monitoring that condition 2 of the human-acceptance decision needs.
- *Alarms.* Four CloudWatch alarms (dead-letter depth, failed or timed-out executions, function errors, expired reviews). No notification target is attached. Add your own.
- *Rollback and drain.* In this order: (1) unset `investigation_ava` in module 03 and re-apply, so the AVA uses the version 1 check; (2) set `investigation.admit_new_requests: false` and re-apply module 04, then list open reviews (`GET /reviews`), and check running executions and the dead-letter queue are empty; (3) set `investigation.enabled: false` and re-apply. Step 3 removes the table and bucket and any open tasks in them. Reconcile open reviews with a person first. Turning `enabled` off first leaves the AVA calling actions that no longer exist.
- *Cost.* About $2.80 a month idle with the investigation on (KMS keys, the secret, four alarms). The panel adds about $1 a month. An AgentCore session bills only while an investigation runs. Each investigation is up to the model-turn cap plus one verifier call. A larger `model_id` costs more. Per-investigation cost is estimated, not measured, until the measure run.

**What they can't do.** Put a secret in a parameters file (the Genesys OAuth client is in Secrets Manager). Use real patient data. Reset records, empty queues, `terraform destroy` or delete anything in AWS or Genesys without the maintainer's approval and a list of what goes. Keep the demo agent On Queue while evals run.

**What the system guarantees them**
- Every function has its own least-privilege role. Resources carry `project=careconnect` and `careconnect:module=04-multi-agent`.
- Logs hold IDs, states, counts and reason codes only (E14). Both AI entry points are red-teamed (E10).
- The flag defaults to the GA path. Off keeps legacy behavior.
- Rollback leaves no wrong answer behind, only unanswered questions.

## 8. Cross-checks that apply to every persona
- No answer of "approved", "covered", a call-back or a time reaches a patient. The smoke test checks answers against a forbidden-words pattern.
- Document text, queries, quotes and rationale stay in protected storage, not in logs.
- The model never chooses a patient, a tenant or a task.

## 9. Which persona acts at each step, and what is exercised today

"Smoke" is `scripts/release/e_investigation.py` in this branch (areas `patient`, `eval`, `review`, `workflow`, `safety`; opt-in `gold`, `measure`). "Gold" is the gold set run with `--only gold`. The main checkout's README lists a `panel` area and a scripted patient chat. They are on another branch and are not in this script.

| Step | Persona who acts | Exercised today? |
|---|---|---|
| S1 Patient asks, AVA calls the tool | Patient, AVA | The bridge's version 1 and 2 routes are called directly (P01 to P09), the way the AVA's tools call them. The live AVA chat is **not exercised**. |
| S2 Fast path | Patient (reads), rules agent | Partly. P02 checks an out-of-scope answer is final with no task. The smoke test does not check a full fast-path rules answer end to end for the labeled patients. |
| S3 Pending, hold wording, handoff | AVA, patient | The bridge's pending answer, `needs_person` and wording are checked (P03, P08, P09, E-esc). The AVA saying the hold wording and `request_handoff` into the queue are **not exercised**. |
| S4 Investigator search | Investigator | Smoke `eval` runs the labeled corpus patients against labels (E-*). Gold runs every case, 3 times. |
| S5 Provenance, verifier | Investigator, verifier | Smoke `eval` checks the verifier answered (not `unavailable`), nothing quarantined by mistake, and the hostile passage withheld. Gold scores the model's answer and the system's outcome. Verifier `unavailable` as a non-pass is covered by unit tests only. |
| S6 Review created, workitem | System, reviewer | Smoke checks the review has a candidate and no evidence for unknown (E-esc) and that a workitem exists (NOT RUN when Genesys Cloud can't be asked). |
| S7 Specialist accepts chat, panel opens | Reviewer | The panel is being built. **Not exercised.** The review API's view is called directly (R04). |
| S8 Decision | Reviewer | Smoke `review` (needs a person's sign-in, else NOT RUN): list (R03), view (R04), stale refused (R05), accept (R06), reject, more information, a repeated decision refused (R09), defer (R10). The panel's buttons are **not exercised**. The two-reviewer race is covered by unit tests and the stale and repeat checks, not by two live users. |
| S9 Recheck, rules decide | Rules agent, system | R06 checks the recheck, the rules' determination and the result record on an eval task. |
| S10 Result to patient | Reviewer, patient | The fixed wording is checked at the bridge (P08). **Send to patient**, **Copy wording** and the patient seeing it in the chat are **not exercised**. |
| S11 Chat ends, workitem | System, reviewer | The `chatend` path is **not exercised** in this script. Workitem existence for a review with no live chat is checked (E-esc). |
| S12 Expiry | System | Smoke `workflow` W01 invokes the step the state machine's timeout runs and checks `EXPIRED`. It does not wait 72 hours. |
| S13 Operate | Operator | Preflight and `check_all` are separate. Smoke `safety` runs E14 and E10. Gold and `measure` run only with `--only`. The measure run and the dashboard are **not exercised** yet. Rollback and drain are **not exercised** by automation. |
