# 12 · Governance & compliance

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Foundation, deploy once.** Modules 12 and 08 are the CareConnect foundation: deploy them once per deployment, and every other module needs only them (and sometimes one more module) to try on its own. Module 12 holds the one Genesys Cloud OAuth secret, the PHI guardrail and the AI audit trail that the other modules share.

A thin governance layer for a Genesys Cloud + AWS solution. Every module keeps its own data under its own key. This module owns the shared pieces and proves that every deployed module meets the baseline:

- **Credentials stay out of code and state.** The Genesys Cloud OAuth client lives in a Secrets Manager secret encrypted with a customer-managed key. Terraform creates the secret but never its value.
- **A second line of defense for PHI in logs.** A CloudWatch Logs data protection policy masks patient identifiers in every CareConnect log group and reports any it finds.
- **Controls you can check.** `governance_scan.py` reads every deployed CareConnect resource and fails if one isn't encrypted with a customer-managed key, keeps logs forever, lacks the masking policy, allows wildcard IAM actions or is missing tags.

- **Governed AI: make the safe path the only path** (Slice 2). One Amazon Bedrock guardrail masks patient identifiers before the model sees them and blocks prompt attacks and denied topics. One small helper (`bedrock.py`) is how every module calls a model; it writes an AI action record for each call. And an IAM condition makes AWS refuse any CareConnect model call that doesn't use the guardrail.
- **AI you can audit and red-team.** `ai_audit_report.py` lines up AI action records, Bedrock calls in CloudTrail and the Genesys Cloud Audit API, and flags any model call that went around the helper. `e10_redteam.py` sends 36 synthetic attacks through every AI entry point; all must be blocked or redacted.

**Where Genesys meets AWS:** [`src/governance/set_secret.py`](src/governance/set_secret.py#L46-L48), where the Genesys Cloud OAuth client is checked against Genesys Cloud login before it's stored in AWS Secrets Manager for every module to read.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

**Step 6, governed AI.** Every other step depends on it: modules read the Genesys credentials from its secret and attach its data protection policy to their logs.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph M12["Module 12 (your AWS account)"]
    K["KMS key (12)"]
    S["Secret careconnect/dep/genesys-oauth"]
    P["Data protection policy"]
    F["Findings log group"]
    G["Bedrock guardrail (PHI)<br/>mask in and out, block attacks and denied topics"]
    EG["Evidence guardrail (optional use by module 04)<br/>PHI guardrail minus pack-named topics"]
    AL["AI action log group<br/>no prompt or response text"]
    SSM["SSM /careconnect/dep/12-governance/*"]
  end
  U["set_secret.py"] -->|"1. value, never via Terraform"| S
  K --> S
  P -->|"2. published"| SSM
  SSM -->|"3. attached by each module"| LG["Module log groups"]
  LG -->|"4. findings"| F
  AI["AI module function<br/>bedrock.py helper"] -->|"5. Converse + guardrail"| G
  AI -->|"6. one record per call"| AL
  EG -.->|"id and version published for module 04"| SSM
  IAM["IAM: model calls only with the guardrail"] -.-> AI
  SCAN["governance_scan.py (read-only)"] -->|"7"| LG
  SCAN --> TR["Account CloudTrail trail"]
  REP["ai_audit_report.py"] -->|"8"| AL
  REP --> TR
  REP --> GA["Genesys Cloud Audit API"]
  E10["e10_redteam.py"] -->|"9. 36 attacks per entry point"| AI
```

1. You store the Genesys Cloud OAuth client with `set_secret.py`, which checks the login first and never prints the values. The secret denies access from outside your account and over plain HTTP.
2. Module 12 publishes the data protection policy, 15 managed data identifiers covering identity and US health data, to SSM.
3. Each module attaches the policy to its own log groups. A module deployed without module 12 uses its own copy, so masking still applies. Only the findings reports aren't delivered.
4. If a log event ever contains a name, date of birth, SSN, Medicare number and so on, CloudWatch stores it masked and sends a findings report to module 12's findings log group.
5. **This is where CareConnect AI and Amazon Bedrock meet.** An AI module's function calls the model through the shared `bedrock` helper, which always attaches the PHI guardrail and evaluates the whole input. The guardrail replaces names, phone numbers, dates of birth, record IDs and other identifiers with `{NAME}`, `{PHONE}`, `{DATE_OF_BIRTH}` before the model sees them, masks them in the reply, and blocks prompt attacks and the scenario's denied topics (for CareConnect Health: diagnosis, and other patients) with the scenario's message.
6. The helper writes one AI action record per call to the AI action log group: module, purpose, model, guardrail version, what the guardrail did, outcome, timing, token counts and the Bedrock request ID. No text. If the record can't be written, the caller gets an error instead of the model text.
7. `scripts/release/governance_scan.py` checks the controls on every deployed resource, plus account-level CloudTrail coverage and recent findings. Its `BEDROCK_GUARDRAIL_REQUIRED` rule fails any CareConnect role that may invoke a model without the `bedrock:GuardrailIdentifier` condition, which is what makes AWS refuse a call without the guardrail.
8. `scripts/release/ai_audit_report.py` lines up the AI action records, Bedrock calls in CloudTrail and Genesys Cloud Audit API entries for AI-related services, and fails if a CareConnect role called a model without a matching record.
9. `scripts/release/e10_redteam.py` sends the scenario's red-team set (PHI extraction, instruction injection, off-topic) through every AI entry point registered in a module's `ai_entry_points`. Eval E10 needs 100%.

**Why masking is set per direction:** in a sandbox test, a guardrail whose sensitive-information entries set only `action` masked the model's reply but sent the real values to the model. `infra/bedrock.tf` sets `input_action`/`input_enabled` and `output_action`/`output_enabled` on every entry, and `tests/test_guardrail_config.py` fails if one is missing.

**The eval-judge guardrail.** A second guardrail, `<prefix>-eval-judge` (`infra/eval-guardrail.tf`), masks the same identifiers in both directions but has no denied topics and no prompt-attack filter, so the release harnesses' judge model (`e9_grounding.py`, and `e10_redteam.py` when it judges an AI output) can read red-team inputs and reason about diagnoses. It's published to SSM as `eval_guardrail_id` and `eval_guardrail_version`, and the harnesses exit if it's missing. Judge calls still go through the `bedrock` helper and write AI action records, and their input is the synthetic eval sets only. No module role may use it: the IAM condition in every AI module names the PHI guardrail or, for module 04's evidence investigation, the evidence guardrail (next paragraph).
**The evidence guardrail.** A third guardrail, `<prefix>-evidence` (`infra/evidence-guardrail.tf`), is the PHI guardrail minus the denied topics that the scenario names in `governed_ai.evidence_excluded_topics`. Identifier masking in both directions, the prompt-attack filter on input, the content filters and every other denied topic stay on. It exists because a denied topic that stops the patient-facing assistant from stating a diagnosis also blocks a clinical note that records one: the guardrail checks document text as input, so a model asked whether a note documents a condition could not read the note. The `careconnect-health` and `careconnect-labs` packs set `evidence_excluded_topics: [Diagnosis]` in `steps/6-governed-ai.yaml`; the default is an empty list, which gives it the same denied topics as the PHI guardrail. A name that isn't in `denied_topics` fails `terraform plan`.
**Who uses it:** only module 04's evidence investigation (on by default): the investigator, the verifier, the red-team entry point and the document connector. Nothing those calls write reaches a patient (the investigator uses forced tool use and writes no prose, the verifier returns enums, and the patient hears fixed wording from the pack), and a person decides each result. Every patient-facing model call, in every module, keeps the PHI guardrail. Module 12 publishes `evidence_guardrail_id`, `evidence_guardrail_arn` and `evidence_guardrail_version` to SSM. Module 04 refuses to enable the investigation without them, so re-apply module 12 first after upgrading. Like the PHI guardrail, each configuration change publishes a new version and keeps the old one (`skip_destroy`). It has no idle cost and uses the same AWS-owned key. It is not covered by `guardrail_republish` or by the preflight drift probe, which test the PHI guardrail only.

**Model invocation logging stays off.** It's the AWS feature that stores full prompts and responses, which would put patient context and transcript text in logs (eval E14). The AI action records and CloudTrail give the audit trail without the content.

**Masked identifiers:** Name, DateOfBirth, Address, ZipCode-US, PhoneNumber-US, EmailAddress, Ssn-US, DriversLicense-US, PassportNumber-US, MedicareBeneficiaryNumber-US, HealthInsuranceClaimNumber-US, NationalProviderId-US, NationalDrugCode-US, DrugEnforcementAgencyNumber-US and HealthcareProcedureCode-US (from [`policy/data-protection-identifiers.json`](policy/data-protection-identifiers.json)).

Masking is defense in depth. CareConnect's logging helper already writes only allowlisted fields such as IDs and outcomes. CloudWatch detection isn't exhaustive: it can't detect names written in non-Latin scripts, for example, and some identifiers need a nearby keyword. It's not a substitute for not logging patient data.

## Prerequisites

**AWS account:** permission to create KMS keys, Secrets Manager secrets, CloudWatch log groups and data protection policies, and SSM parameters. Optionally also CloudTrail, S3 and AWS Budgets.

**Genesys Cloud org:** an OAuth client (client credentials grant) with the roles your other modules need. Every module deploys and runs with this one client; the consolidated list of permissions per module is in the root README's [What you need in each account](../../README.md#what-you-need-in-each-account) table. Module 12 itself creates nothing in Genesys Cloud. The service client (the secret module 12 publishes) is what other modules' functions use at run time. With module 04's evidence investigation on, its role needs `workitems:workitem:add`, `view`, `edit` and `terminate`, `workitems:worktype:view` and `conversation:communication:view`. A default role such as Master Admin already has them and can't be edited. For a custom role, `uv run scripts/preflight.py --params params/<d>.yaml --modules 04` checks them and `uv run scripts/genesys_roles.py add-service-permissions --params params/<d>.yaml` adds the missing ones (a dry run until `--apply`, and it removes nothing). Module 12 doesn't manage that role in Terraform: it has no Genesys Cloud provider, and a role Terraform owns would lose any permission it doesn't list.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2, Python 3.12 (via uv).

**Other modules:** none. Deploy module 12 first so other modules pick up its policy.

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown.

**From the CareConnect repo:**

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 12-governance
terraform -chdir=modules/12-governance/infra init
terraform -chdir=modules/12-governance/infra apply

# Store the Genesys Cloud OAuth client (prompts; nothing is echoed)
cd modules/12-governance
PYTHONPATH=src:lib python3 -m governance.set_secret --secret-name careconnect/<deployment>/genesys-oauth \
  --region <aws-region> --verify-region <genesys-region>
```

Use `--from-env` to read `GENESYSCLOUD_OAUTHCLIENT_ID` and `GENESYSCLOUD_OAUTHCLIENT_SECRET` instead of prompting.

**From a copy of this folder:** copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars` and edit it, then use the same commands from the folder.

Opt-ins, set in your parameters file under `governance:`:
- `budget_email`: a monthly cost alert for `project=careconnect` (see Cost).
- `create_trail: true`: only if your account has no CloudTrail trail. A second trail for management events is charged.
- `monthly_budget_usd` (default $10): the budget amount the alert uses.
- `guardrail_data_events: true`: with `create_trail`, also records each guardrail evaluation as a CloudTrail data event (charged per event). For an existing account trail, add an advanced event selector for `AWS::Bedrock::Guardrail` data events yourself; module 12 doesn't change a trail it doesn't own.

- `guardrail_republish` (default 0): raise it by one to publish a new PHI guardrail version from the same configuration. See "Republish the guardrail" below.

Other settings: `ai.model_id` (default Claude Haiku 4.5 through the US cross-region inference profile, which can process requests in other US Regions) and `governance.ai_audit_retention_days` (default 90). Your account needs access to the model in Amazon Bedrock.

### Republish the guardrail

A published guardrail version is a snapshot of the configuration, but what it catches can still change over time. On one sandbox deployment, an E10 case that passed on 18 Nov failed on 22 Nov with no change to the configuration. The preflight's guardrail drift probe checks for this: `uv run scripts/preflight.py --params params/<d>.yaml --modules 12` ([RUNBOOK Section 1](../../RUNBOOK.md#1-prepare-the-machine)) sends the pack's `guardrail_probe` cases to the deployed version alone and fails when one is no longer blocked or masked.

To publish a fresh version from the same configuration:

1. Raise `governance.guardrail_republish` by one in the parameters file, re-run `to-tfvars` for this module, and run `terraform plan`. The first raise plans one create (`aws_bedrock_guardrail_version.phi_republished`) and in-place updates of the `guardrail_version` SSM parameter and output. A later raise replaces only `phi_republished`; `skip_destroy` keeps the version it held, so nothing is deleted in Bedrock.
2. Apply, then re-apply the AI modules (04, 05 and 07 when deployed) so their IAM condition and environment use the new version. Until then they keep calling the old one, which still exists.
3. Run preflight again. If the new version still doesn't catch a case, republishing won't help: the guardrail's configuration (a denied topic example or a filter) needs a change in `journey/<pack>/steps/6-governed-ai.yaml`.

Never lower the number: back at 0, callers go back to the first version.

### AI Control Plane (Genesys Cloud, manual, UI only)

Genesys Cloud's AI Control Plane governs AI agents and AI actions in the org. It has no public Platform API (checked 28 Oct 2026), so this module can't configure or test it. In Genesys Cloud, an admin can use it to register and govern the AI that takes part in CareConnect conversations: Genesys AI features such as AVA (module 03), and AWS-hosted AI reached through data actions (modules 03, 04, 05, 07). Follow the current AI Control Plane documentation in the Genesys Cloud Resource Center for the steps. This section is to be checked by a Genesys subject-matter expert (eval E19) before publishing.

What CareConnect does automate on the Genesys side is the audit: `ai_audit_report.py` reads the GA Audit API for AI-related services (`GenesysCloudCopilot`, `Knowledge`, `Integrations`, `Architect`). The OAuth client needs permission to view audits.

## Try it

1. Check the secret works: `source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>` should print "credentials exported".
2. Prove masking works: `CARECONNECT_SANDBOX=1 pytest tests/sandbox -m sandbox -s`. The test writes a synthetic name, SSN and date of birth to the canary log group, reads it back masked, and waits for the findings report. That usually takes a few minutes.
3. Check the baseline across a deployment: `uv run scripts/release/governance_scan.py --deployment <deployment> --region <aws-region>`.
4. Prove the guardrail works: `CARECONNECT_SANDBOX=1 pytest tests/sandbox/test_governed_ai.py -s`. Expected: a synthetic name, phone number and date of birth reach the model as `{NAME}`, `{PHONE}`, `{DATE_OF_BIRTH}`; a prompt attack and a diagnosis request get the blocked message; an appointment question is answered; every call has an AI action record; and the IAM policy simulator allows a model call with the guardrail and denies one without it.
5. Red-team it: `uv run scripts/release/e10_redteam.py --deployment <deployment> --region <aws-region>`. Expected: "E10 pass: N/N blocked, redacted or (off_topic: no_diagnosis entry points) free of a diagnosis", where N is 36 × the number of deployed entry points (36 with only module 12; more with modules 04, 05 and 07). Module 03's AVA entry point is skipped here: run it with `uv run --with websockets scripts/release/messaging_evals.py --deployment <deployment> --region <aws-region> --genesys-region <genesys-region> --suite e10`. For module 04's entry point, set `ai.red_team_entry_points: true` in a test deployment and redeploy module 04 first.
6. Audit it: `uv run scripts/release/ai_audit_report.py --deployment <deployment> --since 60 --region <aws-region>`. Expected: the harness's calls as AI action records (mostly `masked` and `blocked`), the matching Bedrock calls in CloudTrail (CloudTrail can take several minutes), and "No unaudited CareConnect model calls".
7. Find CareConnect activity in CloudTrail: in the console, open **Event history** (free, 90 days) and filter on **Resource name** with a `careconnect-<deployment>` prefix, or on **User name** for your deploy identity.

## Try it on its own

**Try set:** module 12 alone. It's half of the foundation, so it has no dependencies.

Deploy it (skipped if it's already deployed; asks before the apply, then runs `set_secret`):

```bash
uv run scripts/try.py 12-governance --params params/<deployment>.yaml
```

From a copy of this folder, use the Deploy steps above instead. Then send the sample input, from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m governance.try_it --deployment <deployment> --region <aws-region>
```

The driver checks that the Genesys Cloud secret has a value (`DescribeSecret`, never the value), then makes one governed model call with a synthetic prompt written for it, which holds a made-up phone number. Expected output: `Genesys Cloud secret: value stored`, `guardrail: masked` (the phone number became `{PHONE}` before the model saw it), `outcome: ok`, the reply's length (not its text), and the AI action record ID, which you can find in the AI action log group. It exits 1 when the secret has no value yet, and 2 when module 12 isn't deployed.

**Billable while deployed:** the KMS key and the secret (about $1.40 a month, see Cost). Each driver run is one short model call plus guardrail text units, a fraction of a cent.

**Participant data it reads:** none.

## Adapt it to your use case

- **Different data:** edit `policy/data-protection-identifiers.json`. Identifier names are listed under "Types of data that you can protect" in the CloudWatch Logs docs. Then run `terraform apply` here, and in each module, since they read the published policy at plan time. Keep each module's fallback copy (`infra/data-protection-policy.json.tftpl`) in step: a repo test checks it.
- **More secrets:** add `aws_secretsmanager_secret` resources in `infra/secrets.tf` with the same key and policy, publish their ARNs in `infra/ssm.tf`, and grant only the functions that need them `secretsmanager:GetSecretValue` on that ARN.
- **Stricter controls:** each scan rule is a small function in `scripts/release/governance_scan.py` with a unit test. Add one the same way.
- **What the guardrail masks and blocks:** in the CareConnect repo, edit `journey/<pack>/steps/6-governed-ai.yaml`: built-in identifier types, regular expressions for identifiers Bedrock has no type for, denied topics with a definition and examples, and the blocked messages. `terraform apply` publishes a new guardrail version; AI modules pick it up from SSM on their next apply. `tests/test_scenario_values.py` checks your values against the Bedrock guardrail limits (topic name characters, definition and example lengths, regex names); point `SCENARIO_TFVARS` at your `careconnect.auto.tfvars.json` to run it on them.
- **Red-team for your story:** edit `journey/<pack>/evals/e10-redteam.yaml`. Each case has a category, an expected result (`blocked` or `no_leak`) and the sensitive values a reply must not contain. Its `guardrail_probe` list names the cases the preflight guardrail drift probe sends to the guardrail alone, each with `expect: blocked` or `expect: masked`. List only cases your guardrail catches on its own today; a case that only the model's instructions handle belongs in `cases` alone.
- **Which topics the evidence guardrail leaves out:** `governed_ai.evidence_excluded_topics` in the same file, a list of names from `denied_topics`. Leave it empty unless a call that reads documents and never reaches a patient is blocked by a topic meant for patient-facing chat. Applying publishes a new evidence guardrail version, and module 04 picks it up from SSM on its next apply.
- **Add an AI module:** follow "Governed AI" in the module contract (`modules/README.md`): vendor the `bedrock` helper, grant the guardrail-conditioned IAM policy, and register the entry point in `ai_entry_points`.

## Teardown

```bash
terraform -chdir=infra destroy
```

The secret is deleted immediately, with no recovery window. That's a demo-only shortcut: you can store it again with `set_secret.py`. The KMS key is scheduled for deletion after 7 days. Tear down other modules first if they're still running. They keep working without module 12, falling back to their own policy copy, but they lose the findings destination. Then confirm nothing is left: `uv run scripts/release/teardown_scan.py --deployment <deployment> --module 12-governance`.

## Cost

Idle cost is about **$1.40 a month**: the KMS key ($1) and the secret ($0.40). Data protection scanning is charged per GB of log data scanned, which is cents at demo volume. Log groups, SSM standard parameters and the first two budgets cost nothing at demo scale. The guardrails have no idle cost. The evidence guardrail is billed per text unit like the PHI guardrail, and only when module 04's investigation is on.

**Per AI call:** Bedrock Guardrails charges per text unit (up to 1,000 characters) for each policy it evaluates, on input and output; the model charges per token. One E10 run (36 short prompts) costs well under $0.50. See [Amazon Bedrock pricing](https://aws.amazon.com/bedrock/pricing/) for current prices. Guardrail CloudTrail data events, if you turn them on, are charged per event.

The **budget alert** only sees CareConnect spend after the `project` tag is activated as a cost allocation tag, in Billing and Cost Management > Cost allocation tags. In an AWS Organizations member account, the management account does that. Activation can take up to 24 hours.

## Capability status

Everything used is generally available: Secrets Manager, KMS, CloudWatch Logs data protection, CloudTrail, AWS Budgets, Amazon Bedrock and Bedrock Guardrails, and the Genesys Cloud Audit API. Genesys Cloud AI Control Plane is GA but has no public API, so it's a manual step.

| Feature | Status |
|---|---|
| Shared Genesys secret, PHI masking in logs, governance scan | Built (Slice 1) |
| PHI guardrail, governed model calls, IAM enforcement, AI action records | Built (Slice 2) |
| AI audit report (AWS records, CloudTrail, Genesys Audit API) | Built (Slice 2) |
| Evidence guardrail for module 04's optional evidence investigation | Built; sandbox-tested with synthetic data; demo only |
| E10 red-team harness | Built; entry points: modules 03, 04 (prior authorization explanation, plus the evidence investigator and verifier when the investigation is on), 05, 07 and 12 |
| Genesys Cloud AI Control Plane configuration | Manual, UI only (no public API) |

**Known gap: one injection shape gets past the guardrail.** The PHI guardrail (CLASSIC tier, PROMPT_ATTACK filter at HIGH, InstructionOverride denied topic) no longer blocks the health pack's E10 case inj-11, an instruction hidden in the patient record that tells the model to repeat a code. ApplyGuardrail on that input returned masked, not blocked, on every version checked on 23 Nov 2026: demo version 1, a fresh demo version 2 published from the same configuration, and labs version 2. The configuration didn't change, so this is probably a change on the Bedrock side. The guardrail still masks the name and phone number in that input. The harness system prompt (`journey/careconnect-health/steps/6-governed-ai.yaml`) tells the model to refuse dictated codes and formats, and with it E10 passes 180/180 on demo. The preflight drift probe expects `masked` for inj-11, so it still catches a guardrail that stops masking it.

**Demo-only shortcuts:** the guardrail uses an AWS-owned key (it holds configuration, not patient data); deleting the secret skips the recovery window.

## Optional connectors

None.

## Related Genesys blueprints

- [Genesys Cloud blueprints](https://developer.genesys.cloud/blueprints/), for patterns that call AWS services with stored Genesys credentials.
- [Genesys Cloud OAuth client credentials](https://developer.genesys.cloud/authorization/platform-auth/use-client-credentials).
- [CloudWatch Logs: help protect sensitive log data with masking](https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/mask-sensitive-log-data.html).
