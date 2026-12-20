# 08 · Backend / EHR data

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Foundation, deploy once.** Modules 12 and 08 are the CareConnect foundation: deploy them once per deployment, and every other module needs only them (and sometimes one more module) to try on its own. Module 08 is the synthetic EHR that verification, self-service, coverage checks and reminders all read through.

Keep patient data in your own AWS account, behind one EHR interface, and let Genesys Cloud reach it through **data actions**. By default that's **Web Services Data Actions** calling an Amazon API Gateway HTTPS endpoint with a shared key. **AWS Lambda Data Actions** with a cross-account IAM role are a one-variable switch (`genesys_transport`).

You get a small synthetic EHR (DynamoDB with FHIR-shaped records), ten EHR operations (eight of them Genesys data actions) and two follow-up operations, with JSON Schema contracts, and the matching Genesys Cloud integration and data actions, all created with Terraform (CX as Code plus the AWS provider). Two patterns are worth copying even if you keep your own backend:

- **Verification that doesn't leak.** `verify_patient` returns an opaque, short-lived `patient_ref`, never a record ID, and returns no patient data unless exactly one record matches.
- **The EHR enforces confirmation.** Record changes take two steps: `prepare_*` returns a summary and a one-time `confirmation_id`, and only `confirm_change` with `patient_confirmed: true` applies it. No flow or agent can skip the confirmation.

**Where Genesys meets AWS:** [`infra/api.tf`](infra/api.tf#L3-L6), where Genesys Cloud's Web Services Data Actions call the API Gateway endpoint with a shared key, and the Lambda functions check it before running any operation.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

- **Step 1, intelligent front door:** the inbound flow (module 01) calls `verify_patient` before any self-service, then `get_patient_context` to greet the patient.
- **Step 2, agentic self-service:** AVA tools (module 03) list medications, slots or report status, and make changes through the two-step write operations. Which of these a deployment has depends on what the scenario configures.
- **Step 3, multi-agent collaboration:** module 04's bridge reads `get_coverage_summary` (a fictional plan ID and yes/no facts) for the prior authorization agent. If the patient wants a person to follow up, the AVA opens a benefits case with `prepare_case` and `confirm_change`. With module 04's optional evidence investigation on, its coordinator reads `get_coverage_facts_v2` instead, which keeps "not known" apart from "no", and its recheck uses `get_coverage_facts_for_subject` (see Operations).

## Architecture

The diagram source is [`architecture.mmd`](architecture.mmd):

```mermaid
flowchart LR
  subgraph G["Genesys Cloud org"]
    F["Architect flow or AVA tool"] -->|"1"| DA["EHR data actions<br/>(schema contracts)"]
    DA --> I["Web Services Data Actions integration<br/>credential: shared API key"]
  end
  subgraph A["Your AWS account"]
    I -->|"2. HTTPS POST /read, x-careconnect-key"| API["API Gateway HTTP API<br/>throttled, access logs"]
    API -->|"3"| LR["Lambda ehr-read"]
    API -.->|"3. /write only when writes are enabled"| LW["Lambda ehr-write"]
    LR -->|"4"| T[("DynamoDB<br/>records (default backend), lookups,<br/>sessions, confirmations, outbox<br/>KMS customer-managed key")]
    LW -->|"4"| T
    LR --> CW["CloudWatch Logs<br/>safe fields only"]
    LW --> CW
    S["SSM Parameter Store<br/>/careconnect/&lt;deployment&gt;/08-ehr-data/*"]
    HL[("AWS HealthLake FHIR R4<br/>optional: ehr_backend = healthlake<br/>same KMS key")]
    LR -.->|"4. records, SigV4"| HL
    LW -.->|"4. records, SigV4"| HL
  end
  X[("External FHIR R4 server<br/>optional connector<br/>synthetic data only")]
  LR -.->|"4. records, HTTPS"| X
  LW -.->|"4. records, HTTPS"| X
  L["Loader (your machine)<br/>synthetic FHIR bundles"] -->|"0"| T
  AC["AWS callers (module 04 bridge, module 10)<br/>lambda:InvokeFunction"] -.-> LR
  AC -.-> LW
  AC -.-> LF["Lambda ehr-followup"]
  LF --> T
  LW -.->|"optional"| SN["ServiceNow connector"]
```

0. The loader writes synthetic FHIR bundles into the table. It refuses any bundle that isn't tagged as test data (`HTEST`).
1. A flow or AVA tool calls an EHR data action. Genesys Cloud checks the input against the action's contract.
2. Genesys Cloud POSTs the operation name and input to the module's API Gateway endpoint, sending the shared key from its credential in the `x-careconnect-key` header. **This is where Genesys Cloud and AWS meet.** No cross-account IAM trust is involved, so this works in AWS accounts whose security controls deny roles trusted by outside accounts.
3. API Gateway invokes the read function. The write route exists only when writes are on (`ehr.write_operations`, or `enable_write_operations` in a copy).
4. The function compares the key with the value in Secrets Manager (constant time), then validates the input against the same schema, runs the operation, drops any field not in the output schema, and logs only safe fields (operation, outcome, reason code, `patient_ref`, duration). A missing or wrong key gets 401, and the EHR is never touched.

The dotted lines at the bottom of the diagram are the AWS-only paths. Module 04's bridge invokes the read and write functions directly (`lambda:InvokeFunction`) for `get_coverage_summary` and `record_coverage_check`. Module 10 invokes `ehr-followup` for follow-up grants (see below). With the ServiceNow connector on, the write function invokes the connector's function when a patient confirms a benefits case.

**Lambda transport** (`genesys_transport = "lambda"`): an AWS Lambda Data Actions integration assumes an IAM role trusted by Genesys Cloud's AWS account, with your org ID as the external ID, and invokes the functions directly. That's the pattern in Genesys's Lambda data actions documentation. Some managed AWS accounts automatically deny roles trusted by outside accounts. If yours does, keep the default.

**Secure data actions:** web messaging flows (inbound message and digital bot flows) can't call secure data actions, so the read actions are non-secure by default (`secure_read_actions`). Their inputs and outputs can appear in Genesys flow execution data, which is acceptable only because the data is synthetic. Write actions are secure by default (`ehr.secure_write_actions`). Module 03's AVA runs in a digital bot flow, which can't call secure actions, so set it to false when you deploy module 03.

### Operations

| Operation | Function | Returns |
|---|---|---|
| `verify_patient` | read | `matched` with a `patient_ref`, `multiple_matches` (and whether a disambiguation factor could help), or `not_found` |
| `get_patient_context` | read | First name, preferred language, counts of active medications and upcoming appointments |
| `list_active_medications` | read | Up to 20 active medications. Only when the scenario configures `medication_requests` |
| `list_available_slots` | read | Up to 10 open slots for a service, computed from the schedule |
| `list_diagnostic_reports` | read | Up to 10 reports, newest first: name, whether it's ready and, when ready, its date and whether it was reviewed. Status only, never values (see below). Only when the scenario configures `diagnostic_reports` |
| `prepare_medication_request` | write | `ready` with summary and `confirmation_id`, or `not_eligible` with a reason. Only when the scenario configures `medication_requests` |
| `prepare_appointment` | write | Same shape, for a slot |
| `prepare_case` | write | Same shape, for a benefits case about a procedure (only for the results the scenario offers a case for) |
| `prepare_communication_request` | write | Same shape, for a request that a person contacts the patient about one of the scenario's topics. One open request per patient and topic. Only when the scenario configures `communication_requests` |
| `confirm_change` | write | `applied` with the new record ID, or `rejected` with a reason |
| `get_coverage_summary` | read, direct AWS invocation only | The patient's fictional plan ID and yes/no facts. Not a Genesys data action; refused over HTTPS |
| `get_coverage_facts_v2` | read, direct AWS invocation only | The plan ID and one status per fact: `true`, `false`, `unknown` or `conflicting`. Unlike the yes/no summary, a missing record is `unknown`, never `false`. Used by module 04's evidence investigation (on by default). Not a Genesys data action; refused over HTTPS |
| `get_coverage_facts_for_subject` | read, direct AWS invocation only | The same answer as `get_coverage_facts_v2`, for a patient named by `subject_key` instead of a session. For module 04's recheck after `patient_ref` has expired. Only a key that `get_coverage_facts_v2` returned earlier can be looked up. Not a Genesys data action; refused over HTTPS |
| `record_coverage_check` | write, direct AWS invocation only | Module 04's bridge records the determination its agent returned for the session and procedure, so `prepare_case` can check it. Not a Genesys data action; refused over HTTPS |

An operation the scenario doesn't configure gets no data action and answers `not_found` (`not_configured`, or `medication_not_found` for the medication operations) if called anyway.

**Report status, never values.** `list_diagnostic_reports` lists the patient's `DiagnosticReport` records whose category is one of `diagnostic_reports.categories` and whose status is in `ready_statuses` or `pending_statuses` (any other status, such as `entered-in-error`, isn't listed). `ready` is true for a ready status. Only ready reports carry `date` (`issued`, else the effective date) and `reviewed` (true when the report names a results interpreter). The function never reads values, interpretations, conclusions, attached documents or the Observations behind a report, and the output contract has no field for them.

**Communication requests.** `prepare_communication_request` takes a `topic_id` from `communication_requests.topics`. After the patient's yes, `confirm_change` creates a FHIR `CommunicationRequest` (`status: active`, category code = the topic ID, tagged `HTEST`) and a guard, so the same topic can't be requested again while that one stands.

Contracts: [`schemas/`](schemas/) (input and output for each operation, with examples). Business outcomes like `not_found` are normal responses your flow can branch on. Only malformed input or internal errors make the data action fail.

## Prerequisites

**Genesys Cloud org**
- An OAuth client (client credentials) with roles that can manage integrations, credentials and data actions. To run the sandbox tests, it also needs to execute data actions.
- The Web Services Data Actions integration available in your org (or AWS Lambda Data Actions, for the lambda transport).
- Your organization ID (Admin > Organization Settings).

**AWS account**
- Permission to create IAM roles, KMS keys, DynamoDB tables, Lambda functions, API Gateway HTTP APIs, Secrets Manager secrets, CloudWatch log groups and SSM parameters.
- Any Region. Genesys Cloud can invoke Lambda functions in a different Region from your org.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2, Python 3.12 (via uv).

**Other modules:** optional: [12-governance](../12-governance/) (shared log policy; in the CareConnect repo, also the Genesys OAuth secret used by `genesys_env.sh`). With `connectors.servicenow.enabled`, deploy [`connectors/servicenow`](../../connectors/servicenow/README.md) first.

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown.

**From a copy of this folder** (the single-module path: export the Genesys Cloud OAuth client directly, no module 12 needed):

```bash
cp infra/terraform.tfvars.example infra/terraform.tfvars   # then edit it
export GENESYSCLOUD_OAUTHCLIENT_ID=... GENESYSCLOUD_OAUTHCLIENT_SECRET=... GENESYSCLOUD_REGION=us-east-1
terraform -chdir=infra init
terraform -chdir=infra apply
PYTHONPATH=src:lib python3 -m ehr.loader --bundles <folder of HTEST-tagged FHIR bundles>
```

**From the CareConnect repo**, with a parameters file that sets `genesys.org_id`:

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 08-ehr-data
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/08-ehr-data/infra init
terraform -chdir=modules/08-ehr-data/infra apply
uv run scripts/load_ehr.py params/<deployment>.yaml
```

Which parameters later steps need:

- **Module 03 (step 2):** set `ehr.write_operations: true` and `ehr.secure_write_actions: false`. Module 03's plan fails without writes.
- **Module 04 (step 3):** the scenario's step 3 inputs (`steps/3-multi-agent.yaml`), which turn on `prepare_case` and configure the plans and coverage facts.
- **ServiceNow cases:** set `connectors.servicenow.enabled: true` and deploy `connectors/servicenow` first. The plan reads its `case_function_arn` from SSM and fails without it.

Apply takes about 2 minutes, plus up to about 16 minutes on the `healthlake` backend while the data store is created. If your org is in the European Sovereign Region or FedRAMP, set `genesys_aws_account_id` (see `infra/variables.tf`).

## Try it

1. In Genesys Cloud, go to **Admin > Integrations > Actions** and open **CareConnect EHR - verify_patient (<deployment>)**.
2. On the **Test** tab, enter a family name and birth date for a loaded patient. With the CareConnect Health pack, use the persona's details from `journey/careconnect-health/data/fhir/` (see `organization.yaml`).
3. Expected: `multiple_matches` with `needs_disambiguation: true`. The pack includes a second patient with the same name and birth date.
4. Add the postal code. Expected: `matched` and a `patient_ref`.
5. Test **get_patient_context** with that `patient_ref`. Expected: the first name and three active medications.
6. Wait an hour and try the same `patient_ref` again. Expected: `not_found` with `session_not_found`.

Automated version: `tests/sandbox/test_step1.py` (see its docstring). It also measures p95 latency through Genesys Cloud. The target is 1.5 seconds or less.

## Try it on its own

**Try set:** module 08 alone (half of the foundation). Module 12 is optional: without it, the module's own copy of the data protection policy applies.

**From a copy of this folder**, deploy with the "From a copy" steps in Deploy. **In the CareConnect repo**, one command deploys it, skips it if it's already deployed, asks before the apply, and loads the pack's synthetic data:

```bash
uv run scripts/try.py 08-ehr-data --params params/<deployment>.yaml
```

Send sample input, from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m ehr.try_it --deployment <deployment> --region <aws-region> --verify-file <verify.json>
```

`--verify-file` is a JSON file with `verify_patient` input (for example `{"family_name": ..., "birth_date": ..., "postal_code": ...}`) for a synthetic patient you loaded. The driver validates it against `schemas/verify_patient.input.schema.json` and never prints it; in the repo, `scripts/try.py` writes one from the pack to `.build/try-verify.json` (git-ignored). Without `--verify-file`, it sends `schemas/examples/verify_patient.input.primary.json`, which matches no loaded patient.

The driver invokes the read function the way a Lambda data action does: `verify_patient`, then `get_patient_context` with the `patient_ref` on a match. Expected output: `verify_patient: matched` (or `multiple_matches` when the file needs a disambiguating factor, or `not_found` for the schema example), then `get_patient_context: ok` with the counts of active medications and upcoming appointments. It prints statuses and counts only, never the answers, the `patient_ref` or record fields.

**Billable while deployed:** the KMS key and the API key secret (about $1.40 a month on the default `dynamodb` backend; the `healthlake` backend bills about $0.27 an hour, see Cost). A driver run costs a fraction of a cent.

**Participant data it reads:** none. Module 01 writes the `patient_ref` it returns to `careconnect.patient_ref`.

## EHR backends

`ehr_backend` (parameters file: `ehr.backend`) picks where clinical records live. Operations, contracts and data actions are the same on every backend.

| Backend | Records live in | Notes |
|---|---|---|
| `dynamodb` (default) | This module's DynamoDB table | Cheapest. Nothing to wait for. |
| `healthlake` | An AWS HealthLake FHIR R4 data store this module creates, encrypted with the module's KMS key | Real FHIR API, SigV4-signed. Billed per hour while it exists (see Cost). |
| `external_fhir` | A FHIR R4 server you point at (`connectors.external_fhir.base_url`) | Optional connector, off by default. See [`connectors/external-fhir`](../../connectors/external-fhir/README.md). |

What stays in DynamoDB on every backend: verification lookups (hashed factors), sessions, pending confirmations, change guards, booked slots and an outbox. Two reasons:

- A one-time confirmation needs a conditional multi-item transaction. DynamoDB has one; FHIR servers don't reliably offer it.
- Matching hashed factors in DynamoDB means names and birth dates are never sent to the FHIR store as search parameters.

**How a confirmed change reaches a FHIR store (outbox).** `confirm_change` runs one DynamoDB transaction that consumes the confirmation, takes the guard or slot, and stores the new record as an outbox item. Then it PUTs the record to the FHIR store with a client-assigned ID and deletes the outbox item. If the PUT fails, the data action fails; retrying the same `confirm_change` finds the outbox item, finishes the PUT and returns `applied` with the same `record_id`. The record is written once.

**Switching backends.** Set `ehr.backend` (and, for external, the connector settings), regenerate tfvars, `terraform apply`, then run the loader again. The loader reads the backend from the Terraform outputs. Records aren't migrated between backends; reloading the scenario pack's bundles is the migration.

**HealthLake timings (us-west-2, measured).** Creating the data store took between 3 and 16 minutes in our runs (16 with this module's customer-managed key); deleting it took about 3 minutes. A PUT takes about 430 ms and a read about 370 ms (p50), so HealthLake reads are slower than DynamoDB. Search is eventually consistent: a record just written can take a few seconds to appear in `list_*` results, though reading it by ID works at once.

**External FHIR.** On a shared server, every record this deployment writes gets the ID prefix `cc-<deployment>-` and the tag `urn:careconnect:deployment|<deployment>`. To delete them:

```bash
PYTHONPATH=src:lib python3 -m ehr.loader --delete-external
```

The function reaches the server over the internet (no VPC). Requests time out after 3 seconds with one retry, and the Lambda timeout is 10 seconds on FHIR backends.

### Follow-up grants (for module 10 reminders)

Reminders go out days after a conversation, long after the 60-minute `patient_ref` has expired. A third function, `ehr-followup`, serves two operations that only AWS callers can use. It's invoked directly with `lambda:InvokeFunction`; it has no Genesys data action and no HTTPS route, and it refuses HTTPS events.

| Operation | Input | Returns |
|---|---|---|
| `create_followup_grant` | a live `patient_ref` | `grant_id` (`fg_…`) valid for 7 days |
| `get_followup_contact` | `grant_id`, `channel` (`voice`, `sms`, `open_messaging`) | `first_name`, plus the phone number for voice and SMS |

A grant can't be used as a `patient_ref`, and it returns nothing else about the patient. The function's role can write only `GRANT#` items.

### Coverage and benefits cases (for module 04)

**Fictional, demo only.** Synthea's coverage records use real insurer names. The scenario's `payer_map` maps each name to a fictional plan (`steps/3-multi-agent.yaml`), and only the plan ID leaves this module. Nothing here describes a real payer's rules.

- **`get_coverage_summary`** reads the patient's active `Coverage` (most recent first) and `Condition` records. It returns `plan_id` and one `{id, present}` per configured fact. A fact is present when any of its Condition codes is on the record and not marked `entered-in-error` or `refuted`. The response contains no payer names, codes or dates. Module 04's bridge invokes the read function directly with `lambda:InvokeFunction` (an AWS caller, like module 10). It's in the function's operation list but isn't a Genesys data action.
- **`get_coverage_facts_v2`** reads the same records and keeps "no" apart from "not known". A fact is `true` when a matching Condition is confirmed (or has no verification status, as in the summary), `false` when a matching Condition is marked `refuted` (the record says it was ruled out), `conflicting` when both exist, and `unknown` when nothing usable matches. Unconfirmed, provisional, differential and entered-in-error Conditions count as nothing. Each fact carries `source` (`structured` or `none`) and `as_of`, the date of the newest matching record (`null` when unknown or undated; a caller must treat an undated fact as not fresh). It also returns `subject_key`, a stable opaque name for the patient (a one-way hash of the record's ID, not the ID) so something kept longer than the session, such as a review task, isn't keyed by the expiring `patient_ref`. The response has no codes, descriptions or payer names. `get_coverage_summary` is unchanged.
- **`get_coverage_facts_for_subject`** returns that same answer for a `subject_key`. `get_coverage_facts_v2` writes a small index entry (key to record ID) each time it runs, so the lookup works only for patients who were verified in a session first. It reads the current records, so a changed record is seen. The index holds an opaque key and a record ID, no patient fields. The entries have no expiry and are removed with the table at teardown. The read function's IAM role may write them (a single item shape, `SUBJECT#<key>`); on the `healthlake` and `external_fhir` backends they live in the module's DynamoDB control table. Nothing calls either operation unless module 04's evidence investigation is on.
- **`prepare_case`** takes `procedure_id`, the `determination` module 04 returned, and the conversation ID. It offers a case only if module 04's bridge recorded that same determination for this session and procedure (`record_coverage_check`), so a case never rests on a value the AVA alone supplied (`no_matching_check` otherwise). **`confirm_change`** then creates a FHIR `Task` (`status: requested`, `intent: order`) tagged `HTEST` and "demo stand-in". `Task.input` keeps the fictional plan, the determination and the conversation ID. A guard allows one case per patient and procedure.
- **ServiceNow** (`connectors.servicenow.enabled: true`, deploy [`connectors/servicenow`](../../connectors/servicenow/README.md) first): the write function invokes the connector's function, which opens the case in ServiceNow. The connector gets the case label, the procedure and plan labels, the determination, the conversation ID and a correlation key (a hash of the confirmation ID, for de-duplication; the confirmation itself never leaves AWS), and no patient identifiers. The `Task` is written first: that consumes the confirmation, so a rejected or second confirmation never opens a case in ServiceNow. Then the case opens there, and the `Task` keeps its number as an identifier. `record_id` is the ServiceNow case number. If the connector fails, the `Task` stays (the patient's yes is kept) and retrying the same confirmation opens the ServiceNow case once.

## Adapt it to your use case

- **Change who counts as verified:** set `verification.primary_factors` and `disambiguation_factors` (`family_name`, `given_name`, `birth_date`, `postal_code`, `phone`), then re-run the loader to rebuild lookups.
- **Change the self-service rules:** `medication_requests.eligibility`, `appointments.services` (weekly hours per service) and the summary templates are all configuration. In the CareConnect repo they live in the scenario pack (`steps/2-self-service.yaml`).
- **Pick the step 2 features:** `medication_requests`, `diagnostic_reports` and `communication_requests` are optional. Leave one out (null) and its operations get no data actions. For example, in `infra/terraform.tfvars`:

  ```hcl
  medication_requests = null          # no medication operations
  diagnostic_reports = {
    categories       = ["RAD"]        # DiagnosticReport.category codes that count
    ready_statuses   = ["final"]
    pending_statuses = ["registered", "partial", "preliminary"]
  }
  communication_requests = {
    label            = "Follow-up request"
    topics           = [{ id = "billing_question", label = "a billing question" }]
    summary_template = "Ask a person from our team to contact {first_name} about {topic}"
  }
  ```

  In the CareConnect repo they come from the scenario pack's `steps/2-self-service.yaml` (`medication_requests`, `diagnostic_reports`, `communication_requests`); a pack may leave any of them out.
- **Add an operation:** add `schemas/<op>.input.schema.json` and `.output.schema.json` (plus examples), a function in `src/ehr/operations.py`, and its name in `READ_OPERATIONS` or `WRITE_OPERATIONS`. Terraform creates the data action from the schemas. For a Genesys data action, also add it to `local.read_operations` or `local.write_operations` in `infra/main.tf`. For an operation only AWS callers may use, add it to `DIRECT_ONLY_OPERATIONS` in `src/ehr/operations.py` and leave it out of those lists; the HTTPS handler refuses it.
- **Use your own EHR:** if it speaks FHIR R4, use `external_fhir` and, if it needs one, a bearer token in Secrets Manager (`connectors.external_fhir.credentials_secret_name`). Otherwise implement the `EhrBackend` protocol in `src/ehr/backends/base.py` (see `backends/fhir.py` for one that keeps control state in DynamoDB). Operations and contracts don't change.
- **Use your own data on a FHIR backend:** HealthLake validates any profile a resource declares in `meta.profile` and rejects resources that don't conform. HAPI rejects references to resources that don't exist. The CareConnect pack declares no profiles and keeps only references it can resolve; check your own bundles for both before loading them.
- **Use your own data:** the loader takes FHIR R4 bundles (Patient, MedicationRequest, Appointment, DiagnosticReport and others). It only loads bundles where every resource carries the `HTEST` tag. That's deliberate: never load real patient data into a demo.

## Teardown

```bash
terraform -chdir=infra destroy
```

Tear down modules 01, 03, 04 and 10 first: they read this module's outputs. With the ServiceNow connector, destroy module 08 before the connector, or re-apply 08 with the connector off.

This removes the Genesys Cloud integration and data actions and every AWS resource, including the table, the HealthLake data store if you chose that backend (about 3 minutes), and their data. The KMS key is scheduled for deletion after 7 days, which is AWS's minimum.

On the `external_fhir` backend, delete this deployment's records from the server **before** destroying (the loader needs the Terraform outputs):

```bash
PYTHONPATH=src:lib python3 -m ehr.loader --delete-external
```

Then confirm nothing is left:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module 08-ehr-data
```

## Cost

Idle cost is about **$1.40 per month**: the KMS key ($1) and the API key secret ($0.40). API Gateway HTTP APIs charge only per request. DynamoDB on-demand, Lambda, SSM standard parameters and CloudWatch Logs cost nothing when idle at demo scale, and DynamoDB storage for 20 patients is well under the free tier.

Per demo, costs are fractions of a cent: a few hundred Lambda invocations and DynamoDB requests. X-Ray tracing is on, and stays within its free tier at demo volume.

**The HealthLake backend is not cheap to leave running.** A data store bills about $0.27 per hour while it exists (about $195 per month) whether or not it's used, plus storage and request charges (us-west-2, checked October 2026; see [AWS HealthLake pricing](https://aws.amazon.com/healthlake/pricing/)). Deploy it for a demo and tear it down afterwards. The `external_fhir` backend adds no AWS cost beyond Lambda and, if used, a $0.40/month secret.

## Capability status

Everything in this module is generally available: Web Services and AWS Lambda Data Actions, CX as Code, and the AWS services. No adapters.

| Path | Status |
|---|---|
| DynamoDB backend | Built (default) |
| Write operations | Built and tested. Genesys data actions are off by default (`enable_write_operations`) |
| HealthLake backend | Built (optional). AWS HealthLake is GA. Created with the `hashicorp/awscc` provider, because `hashicorp/aws` has no HealthLake resource |
| External FHIR R4 backend | Built (optional connector). Tested against the public HAPI FHIR R4 server |

## Optional connectors

- **External FHIR R4:** point the EHR interface at a FHIR R4 server, for example the public HAPI FHIR test server, using synthetic data only. See [`connectors/external-fhir`](../../connectors/external-fhir/README.md).
- **ServiceNow:** open benefits cases in a ServiceNow instance instead of only the EHR stand-in. See [`connectors/servicenow`](../../connectors/servicenow/README.md).

## Related Genesys blueprints

- [Genesys Cloud blueprints](https://developer.genesys.cloud/blueprints/): search for "AWS Lambda" for other Lambda data action examples.
- [Enable an emergency group by calling an AWS Lambda via Genesys Cloud data action](https://developer.genesys.cloud/blueprints/set-emergency-group-lambda-blueprint/).
- [Credential types for the web services data actions integration](https://help.genesys.cloud/articles/credential-types-web-services-data-actions-integration/).
- [About the AWS Lambda data actions integration](https://help.genesys.cloud/?p=178553) and [Create IAM resources to invoke an AWS Lambda function](https://help.genesys.cloud/?p=178689) (lambda transport).

## Rotating the API key

```bash
terraform -chdir=infra apply -replace='random_password.api_key[0]'
```

This updates the Secrets Manager secret and the Genesys Cloud credential together. The functions pick up the new key within five minutes, because they cache it briefly. Demo-only: the key is also in Terraform state, which is local and git-ignored.
