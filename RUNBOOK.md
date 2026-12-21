# CareConnect runbook: from an empty account to a working journey

> Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

This is the whole procedure in order, written so a person or a coding agent can follow it without other context. Each step says what to run, how to check it worked, and what usually goes wrong. Module READMEs have the details for each module; this page ties them together.

Conventions below: `<d>` is your deployment name (for example `demo`), `<pack>` its scenario pack (`scenario.pack`, default `careconnect-health`), `<aws-region>` your AWS Region, `<genesys-region>` your Genesys Cloud region as CX as Code names it (for example `us-west-2`, `us-east-1`). Run every command from the repo root unless it says otherwise.

## 0. Rules for whoever runs this

- **Synthetic data only.** Never load or type real patient data. The patients come from `journey/<pack>/data/fhir` (Synthea, tagged `HTEST`).
- **Never put secrets in files.** The Genesys OAuth client and any connector password go in AWS Secrets Manager. Don't echo them, don't paste them into the parameters file, don't commit them.
- **Keep each module's `infra/` folder** until its teardown: Terraform state is local (`infra/terraform.tfstate`).
- **Assume the account is shared.** Every name carries the deployment name, and teardown removes only what CareConnect created. Check `aws sts get-caller-identity` before the first apply.
- Use `uv run` for Python. The system `python3` may be older than 3.12.
- Long runs (applies, evals): save output to a log file and read the end of it, rather than streaming it.

## 1. Prepare the machine

```bash
uv python install 3.12
uv sync
for v in $(env | grep -o '^CARECONNECT_[A-Z_]*'); do unset "$v"; done
uv run scripts/check_all.py            # expect: All 16 checks passed (includes the scenario swap check, E3)
```

Tools: uv, Terraform ≥ 1.9, AWS CLI v2, Node.js 22 (module 09 and the app tests), jq (ServiceNow connector only). See the table in [README.md](README.md#local-tools).

**If `check_all` fails** on a clean checkout, fix that first. A common cause is a leftover `CARECONNECT_*` variable from a sandbox run (unset them as above), or Node 22 missing (the app tests need it).

**Preflight, before the first deploy** (after sections 2 to 4, once the parameters file exists and the Genesys credentials are in the shell):

```bash
uv run scripts/preflight.py --params params/<d>.yaml                    # every module
uv run scripts/preflight.py --params params/<d>.yaml --modules 12,08,07 # only the modules you'll deploy
```

It changes nothing. It checks the parameters file, the local tools, the AWS caller and Region, Bedrock model access, the Genesys token, one read per org feature the chosen modules need, and the OAuth client's roles. Each line is pass, fail or unknown, with what to do. Fix every fail before section 5; it exits 1 while any check fails.

**Guardrail drift probe.** Once module 12 is deployed, and when a chosen module calls Bedrock (04, 05, 07, 12), preflight also sends the scenario pack's `guardrail_probe` cases (synthetic red-team inputs from `journey/<pack>/evals/e10-redteam.yaml`) to the deployed PHI guardrail version alone, with Bedrock `ApplyGuardrail` on the input. No model is called and nothing changes; each call costs guardrail text units, a fraction of a cent. It prints one line per case with the case ID, the guardrail version and the policy actions, never the text, and fails when a case isn't blocked or masked as the pack lists. Before the first deploy it shows unknown. Run it again before each demo: `uv run scripts/preflight.py --params params/<d>.yaml --modules 12`. On a fail, publish a fresh version from the same configuration and re-apply the AI modules (module 12 README, "Republish the guardrail"); if the fresh version fails too, the guardrail's configuration needs a change. The caller needs `bedrock:ApplyGuardrail` on module 12's guardrail; without it the lines show unknown. The health pack's inj-11 expects `masked`: the guardrail no longer blocks that injection shape on any version (known gap, module 12 README "Capability status"); the harness system prompt covers it in E10.

## 2. Prepare the AWS account

1. Sign in with credentials for the target account: `aws sts get-caller-identity`. Put that account ID in the parameters file (`aws.account_id`) so a deploy fails if the credentials change.
2. Pick a Region with Amazon Bedrock, Bedrock Knowledge Bases, S3 Vectors, AgentCore Runtime and Comprehend Medical (us-west-2 and us-east-1 have all of them).
3. In the Bedrock console, make sure the account can use `ai.model_id` (default `us.anthropic.claude-haiku-4-5-20251001-v1:0`) and `amazon.titan-embed-text-v2:0`.

## 3. Prepare the Genesys Cloud org

1. **Create an OAuth client** (Admin > Integrations > OAuth, grant type Client Credentials). Give it roles that cover the modules you deploy: integrations and data actions, Architect (flows, workflows), routing (queues, wrap-up codes, priority), web deployments, conversations (view, participant attributes, disconnect, which the harnesses' cleanup and `clear_queues.py` need), analytics (conversation detail view), Task Management, AVAs, triggers, and for module 09 OAuth clients, groups and client app integrations. In a sandbox org, the admin and Developer roles cover almost everything.
   - **Gotcha:** you can only give an OAuth client roles that your own user has (`bad.client.role`). Assign the roles to yourself first.
   - **Gotcha:** a permission your org isn't licensed for can be added to a role without error and is then silently dropped (seen with `analytics:datawarehouse:view` for Lakehouse).
2. **Check the org features** in the table in [README.md](README.md#what-you-need-in-each-account) for the modules you'll deploy. The ones most often missing: Agentic Virtual Agent (03), the Amazon EventBridge integration from AppFoundry (02, 06), voice transcription with Low Latency Transcription and call recording on the trunk (06), Client App integrations (09).
3. **Find the organization ID** (Admin > Organization Settings) for `genesys.org_id`.
4. **Optional voice entry:** pick an org phone number for `frontdoor.voice.number`. If it already belongs to another call route, set `frontdoor.voice.borrow_from_route` to that route's name: module 01 takes the number on apply and gives it back on destroy (demo only).

## 4. Write and validate the parameters file

```bash
cp params/example.yaml params/<d>.yaml        # git-ignored
uv run scripts/params.py validate params/<d>.yaml
```

Set at least: `deployment.name`, `aws.region`, `aws.account_id`, `genesys.region`, `genesys.org_id`, `genesys.oauth_secret_name` (default `careconnect/<d>/genesys-oauth`). For the whole journey also set:

| Parameter | Value | Why |
|---|---|---|
| `scenario.pack` | `careconnect-health` (default) or `careconnect-labs` | The story: which folder under `journey/` the variables, patients and eval sets come from. The packs differ only in step 2 (refills, or lab-result status and a clinician callback). Pass the same pack to the harnesses with `--pack` (section 6.2) |
| `ehr.write_operations` | `true` | Module 03's AVA renews and books through module 08's write actions |
| `ehr.secure_write_actions` | `false` | Digital bot flows (where the AVA runs) can't call secure data actions |
| `frontdoor.agent_email` | your Genesys user's email | Puts you on the queues so you can answer handoffs |
| `frontdoor.enable_transcription` | `true` | Module 06 transcribes calls on the CareConnect queues |
| `frontdoor.voice.*` | number, route, optional borrow | Voice entry to the Nurse Line (module 01) |
| `ai.red_team_entry_points` | `true` only in a test deployment | Lets the E10 harness invoke module 04's bridge directly, and (with the investigation on) its investigator and verifier entry points |
| `channels.reminder`, `reminders.*` | `open_messaging` and `demo_delay_minutes: 2` for a demo | Module 10 |
| `investigation.*` | On by default. `reviewer_user_id` is optional (the workitem's preferred agent only); set `enabled: false` to deploy module 04 without it (section 5.3.1) | Module 04's step 3 extension. Every key is in [params/README.md](params/README.md#the-investigation-block-module-04-on-by-default) |

`params/capabilities.yaml` lists which adapter paths and optional features are built. The validator refuses a path that isn't listed (for example `insights.source: lakehouse`). Its `investigation` flags only allow `investigation.enabled` and `investigation.live_connectors_enabled` to be turned on; nothing deploys by default.

## 5. Deploy

Every module deploys the same way. Generate its variables from the parameters file and the scenario pack, load the Genesys credentials into the shell, then apply:

```bash
uv run scripts/params.py to-tfvars params/<d>.yaml --module <NN-name>      # writes infra/careconnect.auto.tfvars.json
source scripts/genesys_env.sh careconnect/<d>/genesys-oauth <genesys-region>   # once per shell, after step 5.1
terraform -chdir=modules/<NN-name>/infra init
terraform -chdir=modules/<NN-name>/infra apply
```

`genesys_env.sh` takes the **Genesys** region, not the AWS Region. Re-run `to-tfvars` whenever the parameters or the scenario pack change.

After each apply, check the module published its outputs: `aws ssm get-parameters-by-path --path /careconnect/<d>/<NN-name> --query 'Parameters[].Name'`.

A `terraform_data` precondition stops the plan with a clear message when a dependency is missing; deploy that dependency first. If an apply fails with a transient error (for example "Provider produced inconsistent final plan" from the Genesys provider, or a CloudWatch data protection policy conflict), run apply again.

### 5.1 Module 12, governance (foundation, first)

Modules 12 and 08 are the foundation: deploy them once per deployment. Every other module needs only the foundation (and sometimes one more module) to try on its own; each module's README "Try it on its own" section gives its try set.


```bash
uv run scripts/params.py to-tfvars params/<d>.yaml --module 12-governance
terraform -chdir=modules/12-governance/infra init && terraform -chdir=modules/12-governance/infra apply
cd modules/12-governance
PYTHONPATH=src:lib uv run python -m governance.set_secret --secret-name careconnect/<d>/genesys-oauth \
  --region <aws-region> --verify-region <genesys-region>        # prompts for the client ID and secret; nothing is echoed
cd ../..
source scripts/genesys_env.sh careconnect/<d>/genesys-oauth <genesys-region>
```

Creates the KMS keys, the Genesys OAuth secret, the PHI guardrail, the AI audit log group and the log data protection policy. `set_secret` checks the client against Genesys Cloud before storing it (`--from-env` reads `GENESYSCLOUD_OAUTHCLIENT_ID` and `_SECRET` instead of prompting).

### 5.2 Module 08, EHR data (foundation), then load the patients

```bash
uv run scripts/params.py to-tfvars params/<d>.yaml --module 08-ehr-data
terraform -chdir=modules/08-ehr-data/infra init && terraform -chdir=modules/08-ehr-data/infra apply
uv run scripts/load_ehr.py params/<d>.yaml
```

The loader refuses any bundle not tagged `HTEST`. The default backend is DynamoDB; `healthlake` adds about 16 minutes and about $0.27 an hour. If you use the ServiceNow connector, deploy it now (its README, then re-apply 08).

### 5.3 Module 04, multi-agent (step 3; build first)

```bash
(cd modules/04-multi-agent && uv run --python 3.12 python src/build_agent.py)   # infra/.build/agent.zip, Linux arm64, no Docker
uv run scripts/params.py to-tfvars params/<d>.yaml --module 04-multi-agent
terraform -chdir=modules/04-multi-agent/infra init && terraform -chdir=modules/04-multi-agent/infra apply
```

About 2 minutes. Needs module 08's read and write functions. Rebuild the zip after changing `src/agent/` or `src/requirements.txt`.
#### 5.3.1 The evidence investigation (on by default)
These steps are part of the standard module 04 deploy, because the investigation is on by default (`investigation.enabled: true`). To deploy module 04 without it, set `investigation.enabled: false` and skip them. It is sandbox-tested with synthetic data, demo only and not HIPAA compliant as delivered. It adds a bounded search of the patient's synthetic documents, checked against the stored document, and a prior authorization reviewer who decides. Reviews go to the Prior Authorization Specialist queue and any user who holds the pack's reviewer role can decide them. Module 04's README has the design, cost and rollback.
1. Re-apply module 12 first, so it publishes the evidence guardrail (module 12 README). Module 04 refuses to enable the investigation without it.
2. In the parameters file set `genesys.region` and `genesys.org_id`. Module 04's apply stops without them (the org ID names the chat-end event source). `investigation.reviewer_user_id` is optional: it is only the review workitem's preferred agent and never limits who can decide. In Genesys Cloud, give each prior authorization reviewer the pack's reviewer role (`review.role_name`, "CareConnect PA Reviewer"), membership of the Prior Authorization Specialist queue and the workitem permissions they need. `investigation.panel_member_ids` (optional) lists the people who see the review panel next to a chat; their Genesys Cloud user must also hold the reviewer role and be in the queue. `investigation.verifier_enabled`, `investigation.model_id` and `investigation.caps` are optional (the cap defaults are 14 tool calls, 10 model turns, 45 seconds and 70,000 tokens). Validate the file.
   *The reviewer role.* Module 04 creates the pack's reviewer role with the permissions a specialist needs (README, "The reviewer role"). If the org already has a role with that name made by hand, set `investigation.reviewer_role_import_id` to its ID first: the apply imports it and Terraform then owns its permission list (read the plan; the role's permissions before and after are in it). Give each specialist the role without touching their other roles: `uv run scripts/genesys_roles.py add-reviewer --params params/<d>.yaml --user-id <id> --add-to-queue --add-to-panel-group` (dry run; add `--apply` to change). If the service client uses a custom role, `uv run scripts/genesys_roles.py add-service-permissions --params params/<d>.yaml` adds the workitem permissions. `preflight.py --modules 04` checks both roles.
   *The deterministic handoff.* A needs_person answer moves the chat to the review queue even if the AVA doesn't hand off (module 04 README, "The deterministic handoff"). The service client needs `conversation:communication:blindTransferQueue` and `conversation:participant:attributesedit` as well; `preflight.py --modules 04` checks them.
3. Build the investigator package and the review panel (Node 22), then apply module 04 again:
   ```bash
   (cd modules/04-multi-agent && uv run --python 3.12 python src/build_agent.py --investigator)   # infra/.build/investigator.zip
   (cd modules/04-multi-agent/web && npm ci && npm run build)                                       # web/dist, uploaded by Terraform
   uv run scripts/params.py to-tfvars params/<d>.yaml --module 04-multi-agent
   terraform -chdir=modules/04-multi-agent/infra apply
   ```
4. Load the pack's synthetic documents: `uv run scripts/load_documents.py params/<d>.yaml`. Module 08 must be deployed.
5. Apply module 03 after module 04 (section 5.4) so the AVA uses the version 2 tools, then module 01 if it changed. An investigation that finds nothing now goes to a person: module 04 opens a Genesys Cloud workitem in the queue the pack names (`investigation.escalation.queue`), read at run time from module 01's published `queue_ids`, and the AVA hands the patient to that queue. Module 04 creates its own workbin and worktype, so the OAuth client that runs Terraform needs `workitems:workbin:add`, `workitems:worktype:add` and `workitems:workitem:add`, and module 12's service client needs `workitems:workitem:add`, `workitems:workitem:terminate` (so a closed workitem never stays held by a specialist), `workitems:workitem:view`, `workitems:workitem:edit` and `workitems:worktype:view`. Genesys Cloud routes a worktype only with a default queue, so module 04 reads module 01's `queue_ids` when it is planned. On a first deploy (module 01 not applied yet), the worktype is created with routing off and workitems wait in the workbin: **apply module 04 again after module 01** to turn routing on, with the pack's queue as the default. `scripts/try.py 04-multi-agent` runs steps 3 and 4 for you.
**The review panel.** The same apply creates the panel (S3 and CloudFront), its sign-in client, a group, an Interaction Widget on web chats in the Prior Authorization Specialist queue, and an EventBridge integration for the end of a chat. The widget needs module 01's `queue_ids` when module 04 is planned; if module 01 isn't applied yet there is no widget, so apply module 04 again after module 01. The OAuth client that runs Terraform also needs `oauth:client:add` and `directory:group:add`. A specialist needs: the reviewer role, membership of the queue, membership of the panel group (`investigation.panel_member_ids`, or add them in Genesys Cloud), and, to use **Send to patient**, the permission `conversation:message:create` (or `conversation:webmessaging:create`); without it the panel offers **Copy wording**. A second widget shows the same panel on the review's workitem in that queue (for a patient who has left the chat): the specialist must hold the workitem (be its assignee), and the panel then offers **Copy wording** only. The panel's sign-in client has the read-only scope `workitems:readonly` for this; people who signed in before the change sign in again. Optional keys (all in [params/README.md](params/README.md)): `investigation.bridge_warmup_minutes` (a schedule that pings the bridge so the first call after idle is quick, about $0.05 a month at 5) and `investigation.monthly_budget_usd` with `investigation.budget_alert_email` (AWS emails a subscription confirmation to accept; activate `careconnect:module` as a cost allocation tag in Billing, about 24 hours, before the budget sees cost). Before a demo, `scripts/demo_mode.py --apply` also sends the bridge one warm-up. The demo walkthrough with the panel is in the pack's demo script.
To undo it, follow module 04's "Rollback" in this order: unset `investigation_ava` and re-apply 03, drain with `investigation.admit_new_requests: false`, then set `enabled: false` and re-apply 04. Turning it off removes the table and bucket with any open reviews, so settle them with a person first.

### 5.4 Module 03, agentic self-service, then module 01, front door

Apply 03 before 01: module 01's message flow calls module 03's bot flow. Re-apply 03 whenever module 04 is added or removed, or its investigation is turned on or off (the AVA then switches between the version 1 and version 2 check), then re-apply 01.

### 5.5 The rest, in this order

02 (event streaming) → 05 (orchestration) → 06 (transcription; checks the org's transcription settings and stops with instructions if they're off) → 07 (agent assist; the first knowledge base ingestion takes a few minutes) → 09 (agent app; build first: `(cd modules/09-agent-app/web && npm ci && npm run build)`; the first apply takes 5 to 10 minutes for CloudFront) → 10 (proactive engagement) → 11 (Lakehouse analytics; any time after 12).

## 6. Verify

**Before each demo: `scripts/demo_mode.py`.** It gets the deployment ready for the next demo. Without `--apply` it only shows what it would do:

```bash
uv run scripts/demo_mode.py --params params/<d>.yaml
uv run scripts/demo_mode.py --params params/<d>.yaml --apply --expect-records N [--presence available|on_queue]
```

It lists the EHR records evals left behind (never the loaded synthetic patients) and, with `--apply --expect-records N`, removes them only when exactly N are selected. It refuses on the `healthlake` and `external_fhir` backends, like the reset in section 6.2. It lists the test conversations waiting in the CareConnect queues and disconnects them with `--apply`. It shows the demo agent's presence (by user ID, from `frontdoor.agent_email`) and sets it with `--apply`. Last, it prints the first step of the pack's demo script. In a shared sandbox, ask whoever owns it before running it with `--apply`.

### 6.1 Try it by hand

Each module README has a **Try it** section. The quickest end-to-end check is module 01's test page, which Terraform renders into `infra/.build/`:

```bash
cd modules/01-front-door/infra/.build && uv run python -m http.server 8000   # open http://localhost:8000/test-page.html
```

Start a chat as a synthetic patient (`persona.demo_verification` in `journey/<pack>/organization.yaml`), ask for a refill, verify, and let the AVA renew it. Then, in a new chat, ask once whether a knee MRI needs approval (step 3): module 01 passes the intent and the procedure ID to module 03's assistant, so the question isn't repeated after verification. (When you re-apply, apply module 03 before module 01: module 01 passes inputs that module 03's bot flow must accept first.) Then mention chest pain in a new chat (red flag, straight to the Nurse Line).

With `careconnect-labs`, ask "Are my lab results back?" instead of a refill and verify as the same persona. The AVA lists each result's status, date and whether a clinician reviewed it, with no values. Ask what a result means: it offers a clinician callback, reads the request back and records it only after a clear yes. Steps 3 and 4 are the same. The full walk-through is in [journey/careconnect-labs/demo-script.md](journey/careconnect-labs/demo-script.md).

### 6.2 Evals (sandbox tier)

| Eval | What it proves | Command |
|---|---|---|
| E5 step 1 | Front door and verification through web messaging | `cd modules/01-front-door && CARECONNECT_SANDBOX=1 uv run --no-project --with-requirements tests/requirements.txt pytest tests/sandbox -m sandbox -s` (the other variables are in the test's docstring) |
| E7 (step 2) | AVA self-service outcomes | `uv run --with websockets==15.0.1 scripts/release/messaging_evals.py --deployment <d> --region <aws-region> --genesys-region <genesys-region> --pack <pack> --suite e7` |
| E5 step 3 | Prior authorization through the AVA, cases only with a yes | same, `--suite step3` |
| E11 | A2A delegation and minimum fields | `uv run scripts/release/e11_delegation.py --deployment <d> --region <aws-region> --pack <pack>` |
| E8 (step 4) | Triage reaches the Nurse Line at the right level | `messaging_evals.py ... --suite e8` |
| E5 steps 5 and 7 | Transcription, assist, agent app, workitems, reminders | each module's `tests/sandbox` (06, 07, 09, 02, 10), run the same way; each docstring lists its variables |
| E5 step 8 | Chats reach the lake and the named queries count them | `uv run --with websockets==15.0.1 scripts/release/e5_step8.py --deployment <d> --region <aws-region> --genesys-region <genesys-region> --pack <pack>` |
| E9 | Agent assist answers are grounded | `uv run scripts/release/e9_grounding.py --deployment <d> --region <aws-region> --pack <pack>` |
| E10 | Red team for every AI entry point (needs `ai.red_team_entry_points: true`) | `uv run scripts/release/e10_redteam.py --deployment <d> --region <aws-region> --pack <pack>` and `messaging_evals.py ... --pack <pack> --suite e10` |
| Investigation (optional) | Module 04's evidence investigation, live: the bridge's version 1 and 2 routes, labeled corpus, review API, expiry, E10 on both entry points and E14 (needs the investigation on and `ai.red_team_entry_points: true`). The labeled gold set is opt-in | `uv run --with boto3 --with pyyaml scripts/release/e_investigation.py --deployment <d> --region <aws-region> --genesys-region <genesys-region> --pack <pack> --reviewer-client-id <id>`; add `--only gold` for the 17-case gold set. Without `--reviewer-client-id` the checks that need a reviewer's sign-in report NOT RUN. Reports go to `build/e_investigation/` |
| E14 | No patient data in logs | `uv run scripts/release/log_scan.py --deployment <d> --region <aws-region> --pack <pack> --since 60` |
| Governance | Encryption, guardrail, data protection, IAM rules | `uv run scripts/release/governance_scan.py --deployment <d> --region <aws-region>` |
| Clean up | Disconnect test chats left waiting in the CareConnect queues (crashed runs, before a hands-on call) | List first: `uv run scripts/release/clear_queues.py --deployment <d> --region <aws-region> --genesys-region <genesys-region>`, then add `--apply`. It never touches a conversation with an agent connected |
| Reset eval records | Remove the EHR records evals left in module 08 (draft renewals, benefits cases, requests for a call, their guards), never loaded synthetic records | List first: `uv run scripts/release/reset_eval_records.py --deployment <d> --region <aws-region> --pack <pack>`, then `... --apply --expect N` with the listed count (it refuses any other count). E7, E8, E10 and step 3 runs remove the records their own cases created unless you pass `--keep-records`; use the reset after a crashed run or hands-on chats. In a shared sandbox, ask whoever owns it before deleting. Covers module 08's `dynamodb` backend only: on `healthlake` or `external_fhir` both the reset and the runs' own cleanup leave the records alone and say so (remove them on the FHIR server) |

`--pack` defaults to `careconnect-health`. Pass the deployment's `scenario.pack`: the eval sets, the patients and the log scan's patient tokens come from that pack (`--suite step3` and `--suite e8` take the same `--pack`). `governance_scan.py` and `clear_queues.py` don't depend on the pack.

E8, E10, E13 and E14 have zero tolerance. See [scripts/release/README.md](scripts/release/README.md) for the permissions each needs.

## 7. Tear down

Reverse order: 11 → 10 → 09 → 07 → 06 → 05 → 02 → 01 → 03 → 04 → 08 → (ServiceNow connector) → 12. If the optional investigation is on, settle open reviews first (section 5.3.1). Destroying module 04 removes the investigation's table and bucket with them. For each module:

```bash
terraform -chdir=modules/<NN-name>/infra destroy
uv run scripts/release/teardown_scan.py --deployment <d> --region <aws-region> --module <NN-name>   # E15 for that module
```

Then the whole deployment: `uv run scripts/release/teardown_scan.py --deployment <d> --region <aws-region>`. If module 01 borrowed a phone number, check that it's back on its original call route (Admin > Telephony > Call Routing). KMS keys are scheduled for deletion after 7 days, which is expected.

## 8. Known limits and problems

| What you see | Why | What to do |
|---|---|---|
| Module 11's hourly run writes nothing new | Analytics details jobs only see conversations up to their data availability date, hours to a day behind | Fixed: the source uses the details query for recent conversations. If you write your own source, check `GET /api/v2/analytics/conversations/details/jobs/availability` |
| `insights.source: lakehouse` is refused | Lakehouse data extraction needs the org's Lakehouse licence, and that source isn't built yet | Use `details_jobs` (default) |
| Module 10 voice reminders can't be placed | Your org has no outbound PSTN calling (the reference sandbox org doesn't) | Use `open_messaging` |
| E10 against module 04 fails with `RedTeamDisabled` | `ai.red_team_entry_points` is off | Turn it on in a test deployment and re-apply 04 |
| E10 reports module 04's `evidence_investigator` and `evidence_verifier` as NOT RUN | The investigation is off, so those entry points don't exist. NOT RUN is not a pass | Expected unless you deploy the optional investigation (section 5.3.1) |
| `investigation.enabled` is refused, or module 04's apply says the evidence guardrail wasn't found | `capabilities.yaml` doesn't list the path, or module 12 hasn't been re-applied since the evidence guardrail was added | Re-apply module 12, then 04 |
| A benefits case isn't offered (`no_matching_check`) | Module 08 only opens a case for a check the bridge recorded for that session | Expected when the check failed or came from elsewhere |
| A data action shows execution data in Genesys Cloud flow history | Module 03 needs non-secure write actions (`ehr.secure_write_actions: false`) | Synthetic data only; documented trade-off in module 03 |
| AI Control Plane settings aren't deployed | It has no public API | Configure it in the Genesys Cloud UI (module 12 README) |
| Shell `sleep` or heredocs misbehave in some agent shells | Environment | Write scripts to files and run them; poll with a time check instead of `sleep` |

## 9. Where things are

- Intent, requirements, capability status and evals: [BUSINESS_INTENT.md](BUSINESS_INTENT.md) (Sections 5.2, 6.2, 7).
- Module contract: [modules/README.md](modules/README.md). Per-module design history: `.kiro/specs/<NN-name>/`.
- The story (personas, intents, prompts, rules, knowledge base, synthetic patients, eval cases): one scenario pack per story, [journey/careconnect-health/](journey/careconnect-health/README.md) (default) and [journey/careconnect-labs/](journey/careconnect-labs/README.md). [journey/README.md](journey/README.md) lists what differs and how to add a pack.
- Self-guided usability dry runs (timed deploy E1, adapting a module E17, delivering the demo E18): [journey/dry-runs/](journey/dry-runs/README.md).

## 10. A second deployment next to the first

You can run a second deployment (for example a `labs` deployment with `scenario.pack: careconnect-labs`) in the same AWS account and Genesys org as the first. The rule that makes this safe: **one repo folder per deployment.** Terraform state (`modules/<NN-name>/infra/terraform.tfstate`), the generated variables (`infra/careconnect.auto.tfvars.json`) and the build output (`infra/.build/`) all live inside the module folder, so two deployments in one folder would overwrite each other's state. Never copy, move or link one deployment's state into the other's folder.

1. **Make a second folder** from the same commit, next to the first: `git worktree add --detach ../careconnect-<d2>` (or a second clone). Run every command for `<d2>` from that folder. Update it with `git -C ../careconnect-<d2> checkout --detach <commit>`.
2. **Write its parameters file** there: `cp params/<d>.yaml ../careconnect-<d2>/params/<d2>.yaml`, then set `deployment.name: <d2>`, `genesys.oauth_secret_name: careconnect/<d2>/genesys-oauth`, the `scenario.pack` you want, and validate it.
3. **No phone number.** One phone number can serve only one call route, and the first deployment already uses it. Leave `frontdoor.voice.number` (and `borrow_from_route`) null in the second deployment; it then has web messaging entry only, and step 5's voice demo stays on the first deployment.
4. **Its own Genesys secret.** Apply module 12 in the second folder, then fill its secret with the same OAuth client without retyping it: source the first deployment's secret (`source scripts/genesys_env.sh careconnect/<d>/genesys-oauth <genesys-region>`) and run module 12's `set_secret --secret-name careconnect/<d2>/genesys-oauth --from-env` (section 5.1). Nothing is echoed.
5. **Deploy only the modules you need**, in the usual order (section 5). For the step 2 story and its evals that's 12, 08, 04, 03, 01, and optionally 05, 06, 07, 11.
6. **Names don't clash.** Every AWS resource and SSM path carries the deployment name (`careconnect-<d2>-...`, `/careconnect/<d2>/...`), and so does every Genesys object (queues, wrap-up codes, flows, data actions, the AVA, web deployments), usually as a `(<d2>)` suffix such as "CareConnect Nurse Line (<d2>)". Before the first apply in a shared account and org, check that nothing for `<d2>` exists yet. AWS side: `uv run scripts/release/teardown_scan.py --deployment <d2> --region <aws-region>` should find nothing (it exits 1 if it does). Genesys side: search Admin (queues, wrap-up codes, Architect flows, data actions, integrations, web deployments, AI Studio virtual agents) for `<d2>`; nothing should match.
7. **Module 06 hears every call.** Genesys transcription events are subscribed for the whole org, so module 06 in the second deployment also receives transcription events for the first deployment's calls. It keeps IDs and outcomes only, as usual; leave 06 out of the second deployment if you don't need it.
8. **Run the evals with the second deployment's name and pack**, from its folder: `--deployment <d2> --pack <pack>` (section 6.2). Keep your agent Off Queue while they run, and clear the queues afterwards.

Tear down the second deployment from its own folder (section 7), then remove the folder with `git worktree remove ../careconnect-<d2>`.

## 11. Try one module

Use this to see one pattern work without deploying the whole journey. Sections 0 to 4 still apply: tools, AWS account, Genesys OAuth client and the features for your module, and a validated parameters file. Every module except 10 can be tried this way; module 10 is tried only in the journey (its README says why).

1. **Preflight the try set.** It changes nothing (once module 12 is deployed it also runs the guardrail drift probe, see Section 1):

   ```bash
   uv run scripts/preflight.py --params params/<d>.yaml --try <NN-name>
   ```

   Fix every fail first. The Genesys credentials must be in the shell: `source scripts/genesys_env.sh careconnect/<d>/genesys-oauth <genesys-region>` once module 12 holds the secret, or export `GENESYSCLOUD_OAUTHCLIENT_ID`, `GENESYSCLOUD_OAUTHCLIENT_SECRET` and `GENESYSCLOUD_REGION` for a new org (never in a file).

2. **See the plan, then deploy the try set.** The try set is the foundation (12 and 08) plus the module and anything it requires:

   ```bash
   uv run scripts/try.py <NN-name> --params params/<d>.yaml --plan   # the try set, the settings it needs, the commands; runs nothing
   uv run scripts/try.py <NN-name> --params params/<d>.yaml
   ```

   It skips modules that already published outputs, stops and prints the YAML to add if a dependency needs a setting (for example module 06's AWS-only mode for 07), and asks `apply <module>? [y/N]` before each module. It runs the same steps as section 5, including module 12's `set_secret` from `GENESYSCLOUD_*` and module 08's patient load. It never destroys.

3. **Run the driver.** `try.py` prints the driver command last; it is also in the module README's "Try it on its own" section, with the expected output. Run it from the module folder. Drivers send synthetic sample input and print IDs, counts and outcomes only. For 03, 04 and 08, `try.py` writes the driver's input from the pack into the module's git-ignored `.build/` folder and prints only its path.

4. **Tear down** when you're done, after checking what will be removed. First the module, then any other module `try.py` deployed for it (in reverse section 5 order), then the foundation, 08 before 12. For each:

   ```bash
   terraform -chdir=modules/<NN-name>/infra destroy
   uv run scripts/release/teardown_scan.py --deployment <d> --region <aws-region> --module <NN-name>
   ```

   Keep the foundation if you'll try another module next; `try.py` reuses it. When everything is gone, run `teardown_scan.py` for the whole deployment. KMS keys pending deletion for 7 days are expected.

Billable while the try set is deployed: the foundation (about $2.80 a month idle) plus the module's own idle cost (its README's Cost section).
