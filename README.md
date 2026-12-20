# CareConnect

An open-source, hands-on reference for using Genesys Cloud and AWS together, set in healthcare: a working demo and a library of reusable integration patterns.

CareConnect follows one synthetic patient through an 8-step journey, from the front door to follow-up and analytics. Each step is built from independent integration modules that you can deploy alone or copy into your own project. All you need is a Genesys Cloud org and an AWS account.

> **Status (December 2026):** all 12 modules and the ServiceNow connector are built and tested end to end in a sandbox Genesys Cloud org and AWS account. Two scenario packs ship (`careconnect-health` and `careconnect-labs`), and the scenario swap check (E3) proves a pack swap needs no code changes. Still open: the retarget proof (E4, a second org and account) and the Builders Hub publishing format. Want to help? Run one of the [usability dry runs](journey/dry-runs/README.md) and share your results in an issue. See [BUSINESS_INTENT.md](BUSINESS_INTENT.md) for scope, requirements and evals.

> **Demo only.** CareConnect uses synthetic data. It is not HIPAA compliant as delivered and is not production ready. Using real PHI needs BAAs with AWS and Genesys, HIPAA-eligible services and your own compliance review.

## Four ways in

Pick the door that matches what you want to do. Working through a coding agent? Point it at [AGENTS.md](AGENTS.md).

| Door | For | Needs | Time | Billable while deployed | Tear down |
|---|---|---|---|---|---|
| [Explore](#explore) | Learners, architects, anyone deciding whether to go further | Nothing: no accounts | Minutes per module | Nothing | Nothing to tear down |
| [Try one pattern](#try-one-pattern) | Builders, learners | An AWS account, a Genesys Cloud org with the module's features, the local tools | ≤ 30 minutes for one module, foundation included (proposed target) | The foundation, about $2.80 a month idle, plus the module's own idle cost (its README's Cost section) | `terraform destroy` for the module, then the foundation; `teardown_scan.py` |
| [Run the journey](#run-the-journey) | Solution consultants, architects, anyone who wants the full demo | Both accounts with every org feature listed [below](#what-you-need-in-each-account) | ≤ 1 working day (proposed target) | Every module's idle cost (each README's Cost section); HealthLake, if you choose it, about $0.27 an hour | [RUNBOOK.md Section 7](RUNBOOK.md#7-tear-down), in reverse order |
| [Make it yours](#make-it-yours) | Builders, contributors | A clone of the repo; accounts only to deploy what you changed | An afternoon | Nothing until you deploy; then as for Try or Run | As for Try or Run |

Every door uses synthetic data only. CareConnect is demo only and not HIPAA compliant as delivered.

### Explore

**Needs:** nothing. **Time:** minutes per module. **Billable:** nothing. **Tear down:** nothing.

Open a module's README from the [module table](#the-journey-and-the-modules). Near the top, **Where Genesys meets AWS** links to the exact file and lines where the two platforms connect, and **See it run** shows what happens at runtime. `architecture.mmd` in each module folder has the diagram. Demo only, synthetic data, not HIPAA compliant.

### Try one pattern

**Needs:** an AWS account, a Genesys Cloud org with the module's features ([below](#what-you-need-in-each-account)) and an OAuth client, the [local tools](#local-tools), and a [parameters file](#configure-a-deployment). **Time:** ≤ 30 minutes for one module, foundation included (proposed target, eval E1). **Billable while deployed:** the foundation (modules 12 and 08, about $1.40 a month each, mostly KMS keys and secrets) plus the module's idle cost in its README's Cost section. **Tear down:** the module's README Teardown section, then 08 and 12 (RUNBOOK.md Section 11).

Modules 12 (governance) and 08 (EHR data) are a small foundation you deploy once. Every other module needs only the foundation, and sometimes one more module. A module whose upstream journey module is absent uses a stand-in resource, and its sample-input driver plays the upstream part.

```bash
uv run scripts/preflight.py --params params/<d>.yaml --try 07-agent-assist   # read-only: features, roles, model access, tools, guardrail drift
uv run scripts/try.py 07-agent-assist --params params/<d>.yaml               # deploys the try set, asks before each apply
```

Then run the driver command that `try.py` prints, from the module folder. Each module README's **Try it on its own** section lists the try set, the expected output and what's billable. Module 10 is the exception: it is tried only in the journey. Where the Genesys channel itself is the lesson (a real chat for 03, a live call for 06), the README says so. Step by step: [RUNBOOK.md Section 11](RUNBOOK.md#11-try-one-module). Demo only, synthetic data, not HIPAA compliant.

### Run the journey

**Needs:** both accounts with every org feature in the [table below](#what-you-need-in-each-account), Bedrock model access, and the local tools. **Time:** ≤ 1 working day (proposed target, eval E1). **Billable while deployed:** every module's idle cost (each README's Cost section); the HealthLake backend, if you choose it, bills about $0.27 an hour while it exists. **Tear down:** [RUNBOOK.md Section 7](RUNBOOK.md#7-tear-down), in reverse deploy order, with `teardown_scan.py` after each module.

```bash
uv run scripts/preflight.py --params params/<d>.yaml   # before the first deploy; changes nothing
uv run scripts/demo_mode.py --params params/<d>.yaml   # before each demo: test records, queues, agent presence, first demo step
```

**To deploy from scratch, follow [RUNBOOK.md](RUNBOOK.md).** It lists every step in order, with the commands, the checks after each step and the known problems. The demo scripts are in each [scenario pack](#scenario-packs). Demo only, synthetic data, not HIPAA compliant.

### Make it yours

**Needs:** a clone of the repo (accounts only to deploy what you changed). **Time:** an afternoon for a new scenario pack (proposed target). **Billable:** nothing until you deploy; then as for Try or Run. **Tear down:** as for Try or Run.

- **A new story:** follow "Add a pack" in [journey/README.md](journey/README.md#add-a-pack). `uv run scripts/check_scenario_swap.py` (eval E3) proves your pack needs no module code changes.
- **One module in your own project:** copy its folder. `uv run scripts/copy_out.py <NN-name>` runs the module's tests from a copy outside the repo (eval E2). The module's README Deploy section lists the variables that replace other modules' outputs.

Demo only, synthetic data, not HIPAA compliant. Using real PHI needs BAAs with AWS and Genesys, HIPAA-eligible services and your own compliance review.

## The journey and the modules

| Step | What the patient experiences | Modules |
|---|---|---|
| 1 | Front door: says what they need, proves who they are | 01, 08 |
| 2 | Self-service: an AI assistant (AVA) renews a prescription or books an appointment. In the `careconnect-labs` pack it says whether lab results are ready, requests a clinician callback and books an appointment | 03, 08 |
| 3 | Multi-agent: the AVA asks a prior authorization agent (A2A) and can open a benefits case. Optionally, when the record can't answer a fact, a bounded evidence investigation and a prior authorization reviewer decide it (on by default) | 04, 03, 08, 12 (ServiceNow optional) |
| 4 | Orchestration: symptoms are triaged and the conversation is prioritized for a nurse | 05 |
| 5 | Agent experience: live transcript, sentiment, suggestions and a summary for the nurse | 06, 07, 09 |
| 6 | Governance across every step | 12 |
| 7 | Follow-up: a workitem for the team, a reminder for the patient | 02, 10 |
| 8 | Insights: conversation facts in a data lake, queried with Athena | 11 |

| # | Module | Pattern | Status |
|---|---|---|---|
| 01 | [Front door](modules/01-front-door/) | Digital bot flow with NLU, verification through data actions, context as participant data; minimal voice entry | Built (Slice 1, voice Slice 4) |
| 02 | [Event streaming](modules/02-event-streaming/) | Genesys Cloud events in EventBridge, processed once into workitems | Built (Slice 1) |
| 03 | [Agentic self-service](modules/03-agentic-self-service/) | Genesys Cloud AVA as code, using module 08's tools; the EHR enforces confirmation | Built (Slice 4; tools chosen by the scenario pack, Slice 6) |
| 04 | [Multi-agent](modules/04-multi-agent/) | AVA → data action → bridge (A2A client) → A2A agent on AgentCore Runtime; rules decide, a governed model phrases | Built (Slice 5); native AVA A2A not shipped, bridge is the GA path. The evidence investigation (investigator on its own AgentCore Runtime, Step Functions, human review) is on by default and sandbox-tested with synthetic data |
| 05 | [Orchestration](modules/05-orchestration/) | Trigger and Architect workflow → Step Functions triage → participant data and priority | Built (Slice 4); Orchestrator not GA, workflow is the GA path |
| 06 | [Transcription and sentiment](modules/06-transcription-sentiment/) | Voice transcription events in AWS, with Comprehend and Comprehend Medical | Built (Slice 3) |
| 07 | [Agent assist](modules/07-agent-assist/) | Grounded suggestions (Bedrock knowledge base on S3 Vectors) and a draft summary | Built (Slice 3) |
| 08 | [EHR data](modules/08-ehr-data/) | FHIR-shaped EHR in AWS behind Web Services data actions with JSON Schema contracts | Built (Slice 1, step 3 additions Slice 5, report status and contact requests Slice 6; true, false, unknown and conflicting coverage facts for module 04's investigation) |
| 09 | [Embedded agent app](modules/09-agent-app/) | React app in the Genesys Cloud workspace, fed over an API Gateway WebSocket | Built (Slice 3) |
| 10 | [Proactive engagement](modules/10-proactive-engagement/) | Reminders scheduled with EventBridge Scheduler, sent by agentless messaging or voice | Built (Slice 3); voice needs outbound PSTN calling, not tested in the reference sandbox org |
| 11 | [Lakehouse analytics](modules/11-lakehouse-analytics/) | Conversation facts land hourly in S3 (minimum fields), Athena queries, reviewed tuning checklist | Built (Slice 5) with the analytics details API; the Lakehouse source waits on the org's licence |
| 12 | [Governance](modules/12-governance/) | KMS, Secrets Manager, log data protection, PHI guardrail, an evidence guardrail for document-reading calls, AI audit, CloudTrail and budget opt-ins | Built (Slices 1 and 2; AI entry points from Slice 3) |
| — | [ServiceNow connector](connectors/servicenow/) | Benefits cases from step 3 open as ServiceNow records | Built (Slice 5), off by default |
| — | [External FHIR connector](connectors/external-fhir/) | Module 08 on a FHIR R4 server, such as a public test server (synthetic data only). Documentation only: the code is in module 08 | Built (Slice 2), off by default |

**Evidence investigation (module 04, on by default).** When a prior authorization check turns on a fact the structured record can't answer, module 04 can search the patient's synthetic documents, check each citation against the stored document, and hand the evidence to a prior authorization reviewer (any user with the reviewer role, working the Prior Authorization Specialist queue) in Genesys Cloud, who accepts, rejects, asks for more information or defers. Only then do the unchanged rules decide. It is on by default (`investigation.enabled: true` in `params/example.yaml`) and sandbox-tested with synthetic data. It needs no named reviewer: reviews go to the queue, and `investigation.reviewer_user_id` is optional (the workitem's preferred agent only). It is demo only, not production ready and not HIPAA compliant as delivered. It needs the `investigation` block of [`params/README.md`](params/README.md#the-investigation-block-module-04-on-by-default), module 12's evidence guardrail and module 04's [README](modules/04-multi-agent/README.md). The AVA uses it once module 03 is applied after module 04, as in the standard deploy order.

The module contract (layout, manifest, naming, tests, security rules) is in [modules/README.md](modules/README.md).

## Scenario packs

Everything story-specific (intents, AVA wording, rules, prompts, knowledge base, synthetic patients, eval sets, demo script) lives in a scenario pack under [`journey/`](journey/README.md). Module code holds no story wording and never reads `journey/`; `scripts/params.py` turns the pack into each module's variables at deploy time.

| Pack | Step 2 story | Demo script |
|---|---|---|
| [`careconnect-health`](journey/careconnect-health/README.md) (default) | The AVA renews a prescription or books an appointment | [demo-script.md](journey/careconnect-health/demo-script.md) |
| [`careconnect-labs`](journey/careconnect-labs/README.md) | The AVA says whether each lab result is ready, its date and whether a clinician reviewed it (never values), requests a clinician callback the patient confirms, and books an appointment | [demo-script.md](journey/careconnect-labs/demo-script.md) |

Steps 3, 4, 5, 7 and 8 are the same story in both packs; step 1 adds a `lab_results` intent and step 6 adds lab-value masking. Pick the pack with `scenario.pack` in the parameters file. The scenario swap check (`uv run scripts/check_scenario_swap.py`, part of `check_all.py`, eval E3) builds every module's variables from each pack, type-checks them and runs the affected module tests, so switching packs needs no change outside `journey/`. To run both stories side by side, deploy a second deployment next to the first ([RUNBOOK.md section 10](RUNBOOK.md#10-a-second-deployment-next-to-the-first)).

## How the modules depend on each other

Modules never import each other's code. They read each other's **deployed outputs** from SSM Parameter Store (`/careconnect/<deployment>/<module>/<key>`), declared under `depends_on` in each `module.yaml`. Modules 12 and 08 are the foundation. A solid arrow is required. A dashed arrow is an optional journey link: without it, the module uses a stand-in or an override variable, and its driver supplies sample input.

```mermaid
flowchart BT
  subgraph F["Foundation (deploy once)"]
    M12["12 Governance<br/>secret · guardrail · AI audit · DP policy"]
    M08["08 EHR data"]
  end
  M08 -.-> M12
  M01["01 Front door"] --> M08
  M01 -.-> M03
  M03["03 Agentic self-service"] --> M12
  M03 --> M08
  M03 -.-> M04
  M04["04 Multi-agent"] --> M12
  M04 --> M08
  M02["02 Event streaming"] --> M12
  M02 -. "wrap-up codes (own if absent)" .-> M01
  M05["05 Orchestration"] --> M12
  M05 -. "nurse queue (own if absent)" .-> M01
  M06["06 Transcription"] --> M12
  M06 -. "voice + journey_step (sample driver)" .-> M01
  M07["07 Agent assist"] --> M12
  M07 -- "transcripts (06 in AWS-only mode)" --> M06
  M09["09 Agent app"] -.-> M12
  M09 -. "queue (own if absent)" .-> M01
  M09 -. "events (stand-in if absent)" .-> M06
  M09 -. "events (stand-in if absent)" .-> M07
  M10["10 Proactive engagement"] --> M12
  M10 --> M08
  M10 -. "FollowUpPlanned" .-> M02
  M11["11 Lakehouse analytics"] --> M12
  SN["ServiceNow connector"] -.- M08
```

**Deploy order for the whole journey:** 12 → store the Genesys secret → 08 → load the synthetic patients → (ServiceNow connector, then re-apply 08) → 04 → 03 → 01 → 02 → 05 → 06 → 07 → 09 → 10 → 11. Module 11 only needs 12, so it can go any time after it.

**Teardown order:** the reverse. 11 → 10 → 09 → 07 → 06 → 05 → 02 → 01 → 03 → 04 → 08 → (ServiceNow connector) → 12. Run `scripts/release/teardown_scan.py` after each module (eval E15).

To try one module, deploy only its try set: the foundation, the module, and any solid-arrow dependency (`scripts/try.py` works it out). Every module also deploys alone from a copy of its folder. Its README's Deploy section lists the override variables that replace other modules' outputs, its "Try it on its own" section gives the try set, and `infra/terraform.tfvars.example` shows the variables. Module 12's guardrail, model and AI audit log have no such variable, so modules 04, 05 and 07, which make governed model calls, always need module 12 deployed first. Module 04's optional evidence investigation also reads module 12's evidence guardrail from SSM. Modules 08 and 12 need no other module. Modules pass context along a conversation as `careconnect.*` participant data ([modules/README.md Section 13](modules/README.md#13-participant-data)).

## Getting started

### Local tools

| Tool | Version | Needed for | Check |
|---|---|---|---|
| [uv](https://docs.astral.sh/uv/) | 0.5 or later | Python environment, tooling, building module 04's agent | `uv --version` |
| Python | 3.12 (installed by uv) | Lambda code and repo tooling. The system `python3` may be older; use `uv run` | `uv run python --version` |
| [Terraform](https://developer.hashicorp.com/terraform/install) | 1.9 or later | Deploying modules (Genesys Cloud and AWS) | `terraform -version` |
| AWS CLI | v2 | Credentials, Secrets Manager, waits during some deploys | `aws --version` |
| Node.js | 22 LTS | Module 09's app, and `check_all`'s app tests | `node --version` |
| jq | any | Storing the ServiceNow connector's secret | `jq --version` |
| Java | 17 | Only to regenerate the synthetic patients (Synthea) | `java -version` |

### Run the checks (no credentials needed)

```bash
uv python install 3.12
uv sync
for v in $(env | grep -o '^CARECONNECT_[A-Z_]*'); do unset "$v"; done   # leftover sandbox settings change test results
uv run scripts/check_all.py
```

`check_all.py` runs the same 16 checks as CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)): hardcoded values, secret scanning, parameters, manifests, layout, READMEs, helper drift, module isolation, payload contracts, the scenario swap (E3: every module's variables built from each scenario pack under `journey/`, type-checked with Terraform, and the affected module tests run against them), Terraform fmt/validate and Checkov, tooling tests, module tests, app tests, and copy-out (each module's tests run from a copy outside the repo).

### What you need in each account

**Genesys Cloud org:** an OAuth client (client credentials) whose roles cover what the modules you deploy create. Licences and features by module:

| Feature | Modules |
|---|---|
| Web messaging, Architect inbound message and digital bot flows, Web Services data actions | 01, 08 |
| Agentic Virtual Agent (AVA) with Virtual Agent in digital bot flows | 03, 04 |
| Architect workflows and process automation triggers | 05 |
| Amazon EventBridge integration (AppFoundry), Task Management | 02, 06 |
| Voice transcription with Low Latency Transcription, call recording on the trunk, a phone number | 01 (voice entry), 06 |
| Client App integrations (Interaction Widget) | 09 |
| Open messaging (default), or outbound PSTN calling and agentless campaigns, or an SMS number | 10 |
| Analytics conversation detail view, and conversations view | 11 |
| Lakehouse data extraction (`analytics:datawarehouse:view`), only for module 11's future Lakehouse source | 11 |

**AWS account:** any account you can deploy into, in a Region with Amazon Bedrock (model access to `ai.model_id`, Claude Haiku 4.5 by default, and `amazon.titan-embed-text-v2:0` for module 07), Bedrock Knowledge Bases and S3 Vectors (07), Amazon Bedrock AgentCore Runtime (04) and Amazon Comprehend Medical (06). The sandbox runs in us-west-2.

### Configure a deployment

```bash
cp params/example.yaml params/<deployment>.yaml   # git-ignored
uv run scripts/params.py validate params/<deployment>.yaml
```

The parameters file says where to deploy and how (`params/schema.json` documents every field), and `scenario.pack` picks the story. Secrets never go in it: the Genesys OAuth client lives in AWS Secrets Manager (module 12 creates the secret). Terraform state is local, in each module's `infra/` folder, so keep the folder until you've run teardown.

## Repository layout

| Path | Contents |
|---|---|
| `BUSINESS_INTENT.md` | Source of truth: intent, requirements (Section 5.2), build approach and capability status (Section 6), evals (Section 7) |
| `RUNBOOK.md` | From-scratch deployment, verification and teardown, step by step; trying one module (Section 11) |
| `AGENTS.md` | Entry point for coding agents: the four doors, their commands and the safety rules |
| `modules/` | One folder per integration module, plus the module contract (`modules/README.md`) |
| `shared/` | Source of truth for small helpers, vendored into each module's `lib/` by `scripts/sync_helpers.py` |
| `journey/careconnect-health/`, `journey/careconnect-labs/` | The scenario packs: everything story-specific (steps, prompts, rules, knowledge base, synthetic patients, evals, demo script) |
| `journey/dry-runs/` | Self-guided usability dry runs anyone can do: timed deploy (E1), adapting a module (E17), delivering the demo (E18) |
| `connectors/` | Optional third-party connectors, off by default |
| `params/` | Parameters schema, capability flags (`capabilities.yaml`) and the example file |
| `scripts/` | Repo checks, parameters, helper sync, data loading (`load_ehr.py`, and `load_documents.py` for module 04's optional investigation), `try.py`, `preflight.py` and `demo_mode.py`; `scripts/release/` holds the sandbox evals and scans, including `e_investigation.py` for the investigation |
| `.kiro/specs/` | One spec (requirements, design, tasks) per module |
| `.github/workflows/` | CI |

## License

MIT. See [LICENSE](LICENSE).
