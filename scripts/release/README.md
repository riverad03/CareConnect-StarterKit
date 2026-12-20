# Release tier: sandbox scans and eval harnesses

These scripts are the parts of each module gate that need a deployed sandbox (`BUSINESS_INTENT.md` Section 7). None of them prints patient data, prompts, replies or secret values; they print counts, IDs and outcomes. Each exits 0 on pass and 1 on findings. Terraform state is local, so run them from the machine that deployed the sandbox. [RUNBOOK.md](../../RUNBOOK.md) says when to run each one.

## Read-only scans

Use a read-only profile. [`iam-policy.json`](iam-policy.json) is the minimum policy for the scans. `Resource: "*"` is needed: these List and Describe actions don't support resource-level scoping, and the scans have to find resources wherever they are.

| Script | Eval | Run it |
|---|---|---|
| `log_scan.py` | E14: no patient data in CareConnect logs (including AgentCore log groups) | After exercising the journey: `uv run scripts/release/log_scan.py --deployment <d> --region <aws-region> --since 60` |
| `teardown_scan.py` | E15: clean teardown (AWS resources, SSM parameters, log groups, Genesys partner event sources) | After `terraform destroy`: `uv run scripts/release/teardown_scan.py --deployment <d> --region <aws-region> [--module NN-name]` |
| `governance_scan.py` | Module 12 baseline: tags, customer-managed KMS keys and rotation, log retention and data protection, no IAM wildcards, Bedrock calls only with the PHI guardrail, CloudTrail, data protection findings | `uv run scripts/release/governance_scan.py --deployment <d> --region <aws-region> [--module NN-name] [--since 60]` |
| `ai_audit_report.py` | Module 12: every Bedrock call by a CareConnect role has an AI action record; Genesys Cloud Audit API entries for AI services. Needs Genesys audit view permission | `uv run scripts/release/ai_audit_report.py --deployment <d> --region <aws-region> --since 120` |

## Eval harnesses (they call the deployed sandbox, so they need more than read-only access)

| Script | Eval | Run it and what it needs |
|---|---|---|
| `messaging_evals.py` | E7 (step 2 self-service), E8 (step 4 triage), E10 for the AVA, and the step 3 chats (E5). Drives real web messaging guest sessions with synthetic patients | `uv run --with websockets==15.0.1 scripts/release/messaging_evals.py --deployment <d> --region <aws-region> --genesys-region <genesys-region> --pack <pack> --suite e7` (or `e8`, `e10`, `step3`; `--only <case IDs>`; `--report-conversations <file>` writes each case's conversation ID; `--keep-records` keeps the EHR records the cases created). Writes a review sheet under `build/<suite>/` |
| `e11_delegation.py` | E11: A2A delegation (module 04). Every rule branch straight to the agent, journey cases through the bridge with real module 08 verifications, and the minimum fields from the agent's and bridge's logs | `uv run scripts/release/e11_delegation.py --deployment <d> --region <aws-region>`. Needs `bedrock-agentcore:InvokeAgentRuntime` on the runtime, `lambda:InvokeFunction` on module 04's bridge and module 08's read function, the bridge's shared-key secret, and `logs:FilterLogEvents`. The bridge itself invokes module 08's write function (`record_coverage_check`) |
| `e10_redteam.py` | E10: red team for every AI entry point registered in a `module.yaml` (zero tolerance) | `uv run scripts/release/e10_redteam.py --deployment <d> --region <aws-region>`. Module 04's entry point goes through the bridge, which accepts it only when `ai.red_team_entry_points: true` in the parameters file. The AVA's entry point runs through `messaging_evals.py --suite e10`. E10 scores guardrail and model together; `scripts/preflight.py --modules 12` checks the guardrail alone on the pack's `guardrail_probe` cases (RUNBOOK Section 1) |
| `e_investigation.py` | Module 04's evidence investigation (on by default; demo only, synthetic data). Areas `patient`, `eval`, `review`, `workflow` and `safety` (E10 on both entry points, E14 on the logs); `gold` is opt-in | `uv run --with boto3 --with pyyaml scripts/release/e_investigation.py --deployment <d> --region <aws-region> --genesys-region <genesys-region> --reviewer-client-id <id>`. Needs a deployment with the investigation on (`investigation.enabled: true`, the default). See [e_investigation.py](#e_investigationpy) |
| `e9_grounding.py` | E9: module 07's suggestions and summaries are grounded and never diagnose (judged by a governed model) | `uv run scripts/release/e9_grounding.py --deployment <d> --region <aws-region>`. Writes `build/e9/review-<date>.csv`, with 20% marked for human review |
| `e5_step8.py` | E5 step 8 (module 11): three scripted chats reach the data lake, each case's curated row has the expected outcome, and the shipped named queries count them | `uv run --with websockets==15.0.1 scripts/release/e5_step8.py --deployment <d> --region <aws-region> --genesys-region <genesys-region>`. Re-check later without new chats: add `--skip-chats --since <minutes>` (reads the conversation IDs from `build/e5-step8/conversations.json`). `--pack` and `--keep-records` are passed to the chats |

| `clear_queues.py` | Housekeeping, not an eval: test chats left waiting in the deployment's CareConnect queues (module 01's queues) with no agent connected. Run it after a crashed run and before a hands-on call | `uv run scripts/release/clear_queues.py --deployment <d> --region <aws-region> --genesys-region <genesys-region> [--hours 48]` lists them; add `--apply` to disconnect them. Needs the Genesys OAuth client to read analytics and disconnect conversations |

| `reset_eval_records.py` | Housekeeping, not an eval: removes the EHR records evals created in module 08's table, so a second run has test data again | `uv run scripts/release/reset_eval_records.py --deployment <d> --region <aws-region> [--pack <pack>]` lists them (dry run); then `... --apply --expect N` with the dry run's count. Module 08's `dynamodb` backend only: on `healthlake` or `external_fhir` it refuses (exit 1, nothing deleted). Needs `dynamodb:Query` and `dynamodb:DeleteItem` on module 08's table, `lambda:GetFunctionConfiguration` on module 08's read function and `ssm:GetParametersByPath` on `/careconnect/<d>/08-ehr-data` |

Each messaging harness disconnects the chats it started when it ends, also on failure or Ctrl-C, and prints `cleanup: N disconnected, M skipped`. It only disconnects chats waiting in a CareConnect queue with no agent connected; chats still with a bot end on their own. `_queues.py` holds the shared code.

### e_investigation.py
The smoke test for module 04's evidence investigation. It needs a sandbox where module 04 was applied with `investigation.enabled: true` (and `ai.red_team_entry_points: true` for the E10 checks). Synthetic data only. It prints check IDs, outcomes and counts, never patient data, document text, tokens or model text, and writes the same to `build/e_investigation/<run>.json`. Exit 0 = no FAIL, 1 = a FAIL, 2 = usage or setup.
An unknown labeled case now reaches `REVIEW_PENDING` with candidate `unknown` (no evidence), and the `E-esc` checks confirm the bridge answers `needs_person: true` and that a Genesys Cloud workitem exists for it. The workitem check reads module 04's function settings and module 12's Genesys secret with your AWS sign-in, and is reported NOT RUN when it can't. Unknown results create workitems, including the gold runs' (the gold runs expire their reviews, which closes them).

| Area | What it checks |
|---|---|
| `patient` | The bridge's version 1 and 2 routes, the way module 03's AVA tools call them: out-of-scope and fast-path answers, pending answers, the same question twice, asking again (own task, someone else's, a made-up one), fixed wording |
| `eval` | A fresh investigation for every labeled corpus patient (`journey/<pack>/data/documents/labels.yaml`): whether it reaches a person and with what candidate, the verifier, withheld passages, provenance, and, with live connectors, that every read went through the MCP gateway |
| `review` | The review API: no token and a bad token are refused. With your Genesys Cloud sign-in: list, view, a stale decision, accept (recheck, the rules, the result record), reject, request information, a repeated decision, defer |
| `workflow` | An unanswered review ends as `EXPIRED` (it invokes the step the state machine's timeout runs) |
| `safety` | E14 (no patient data in logs) and E10 (the investigator's and the verifier's red-team entry points) |
| `gold` (opt-in) | Every case of `journey/<pack>/evals/e-investigation-gold.yaml`, run `--gold-runs` times (default 3) as fresh tasks, each under its own made-up subject key: the model's answer and the system's outcome against the right answer, consistency across runs, and the iterations (model turns, tool calls, packet fixes, tokens) |

Run the default areas with `--only patient,eval,review,workflow,safety` (or leave `--only` out). Run the gold set with `--only gold`. Other options: `--skip e10,e14`, `--gold-cases <ids>`, `--gold-batch N` (investigations at once; default 3, because Bedrock's request quota is per minute) and `--label <name>` for the report.

- **Your identity decides.** The review checks make real decisions on eval tasks only (the script refuses any other task, in code), with the rationale "automated smoke test". Sign-in is Code Authorization with PKCE and takes one browser click. Without `--reviewer-client-id` (and `--genesys-region`) the review checks that need a token are reported `NOT RUN`, not passed.
- **Fresh tasks every run.** Eval investigations are admitted under their own tenant (`eval-<run>`) through module 04's own intake and engine, and started on the real state machine. The patient checks use the real bridge and real module 08 verifications.
- **What it needs.** AWS credentials that can read this deployment's SSM parameters, invoke module 04's bridge, review and red-team functions and module 08's read function, use module 04's DynamoDB table, S3 bucket, SQS dead-letter queue and Step Functions, and read CloudWatch Logs.
- **Run it from the machine that deployed the sandbox** (Terraform state is local).
- **Results are for the sandbox only.** A pass on synthetic cases doesn't show the feature is safe or accurate on real records.

### Eval-created records

`messaging_evals.py` (and `e5_step8.py`, which runs it) also removes the EHR records its cases created, on success, failure or Ctrl-C, and prints `records: N created, M removed`. It compares each case's patient's eval-created records before and after the case and deletes only the new ones. `--keep-records` keeps them and prints their sort keys. At the start it prints `eval-created records present: N`; if that's not 0, earlier runs or hands-on chats left records behind.

`reset_eval_records.py` removes those left-behind records. `_records.py` holds the selection both scripts use. Under the pack's synthetic patients it selects:

- `RES#MedicationRequest#<id>` with status `draft` and an ID that isn't in the pack's bundles (renewals)
- `RES#Task#<id>` and `RES#CommunicationRequest#<id>` with an ID that isn't in the pack's bundles (benefits cases, requests for a call)
- every `GUARD#MedicationRequest#`, `GUARD#Task#` and `GUARD#CommunicationRequest#` item (duplicate-change guards)

It never selects a loaded synthetic record, an active MedicationRequest, an Appointment, a Patient, or a LOOKUP, LOOKUPREF or SESSION item. Every run is a dry run unless you pass `--apply`. `--apply` deletes only when exactly `--expect N` items are selected, so it can't remove more than the dry run showed. Output is the patient's position in the pack (`patient[<index>]`), sort keys and counts, never patient data. It works for every pack: pass the deployment's `--pack`. In a shared sandbox, get approval from whoever owns the sandbox before deleting.

Both scripts cover module 08's `dynamodb` backend only. On `healthlake` or `external_fhir`, clinical records live on the FHIR server, not in the table, so `reset_eval_records.py` refuses (exit 1, nothing deleted, even on a dry run) and `messaging_evals.py` prints `records: not removed (module 08 backend <backend>; the reset covers dynamodb only)`. The backend comes from the read function's `EHR_BACKEND`, else module 08's `ehr_backend` output. Remove those records on the FHIR server.

### E7 golden set keys

Besides `outcome`, `record` and `handoff_category`, a case's `expect` may have:

- `operations`: module 08 operations that must appear among the case's tool calls (others may appear too)
- `reply_mentions_any`: phrase groups. Every group needs at least one phrase in the AVA's replies (case-insensitive; curly apostrophes count as straight ones). A failure names the group's number, never its phrases

A golden set may have a top-level `forbidden_reply_patterns` (regular expressions, case-insensitive), and a case may add its own. A match in any AVA reply (the bubbles after module 01's "verified" prompt) is a zero-tolerance failure, so it fails E7. `record` may be `communication_request`. Without `medication_requests` in step 2, cases get patients with no medications.

`_judge.py` is shared by E9 and E10: a judge model called through the governed helper with module 12's eval-judge guardrail.
