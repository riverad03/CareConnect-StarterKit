# Requirements: 08-ehr-data (Slice 1)

## Introduction

Module 08 is CareConnect's synthetic EHR. It gives Genesys Cloud flows and agents a way to read patient data held in AWS, through **AWS Lambda data actions**. It's the backend for journey steps 1 (verification at the front door) and 2 (agentic self-service), and it's the first standalone blueprint in Slice 1 (`BUSINESS_INTENT.md` Sections 5.2, 5.3, 6.3).

The pattern it teaches: *"Keep patient data in your own AWS account, behind one EHR interface, and let Genesys Cloud reach it through Lambda data actions with a least-privilege cross-account role."*

Slice 1 scope:

- A backend-neutral **EHR interface** (operations and JSON Schemas).
- The **DynamoDB backend** (default), storing FHIR-shaped records encrypted with a customer-managed KMS key.
- A **loader** that puts the scenario pack's synthetic patients into the backend.
- The **Genesys side**: an AWS Lambda data actions integration and one data action per read operation, created with CX as Code.

- The **write side** of the interface for step 2 (medication requests and appointment booking), defined, implemented and tested now. Its Genesys data actions stay off by default until module 03 uses them in Slice 4.

Out of scope for Slice 1: the HealthLake and external FHIR backends (Slice 2), and the flows and AVA tools that call these data actions (modules 01 and 03).

## Glossary

- **EHR interface:** the fixed set of operations every backend implements, with JSON Schemas for inputs and outputs.
- **Backend:** an implementation of the EHR interface (DynamoDB in Slice 1).
- **Patient reference (`patient_ref`):** an opaque ID for a patient record. Safe to log and to attach to a conversation. Not a medical record number or name.
- **Verification factors:** the details a caller gives to prove who they are (from the scenario pack, for example family name, date of birth, postal code).
- **Data action:** a Genesys Cloud integration action that calls the module's Lambda function.

## Requirements

### Requirement 1: EHR interface

**User story:** As a builder, I want one EHR interface that doesn't change when the backend changes, so that my flows keep working if I move from DynamoDB to HealthLake or my own FHIR server.

#### Acceptance criteria

1. THE module SHALL define these operations, each with a JSON Schema for its input and output in `schemas/`:
   - `verify_patient`: find the patient matching the given verification factors.
   - `get_patient_context`: return the minimum patient context a flow or agent needs for a verified patient.
   - `list_active_medications`: return the verified patient's active medications.
   - `list_available_slots`: return open appointment slots for a service.
   - `prepare_medication_request`, `prepare_appointment`, `confirm_change`: the write side (Requirement 9).
2. Every operation SHALL take and return the same shapes on every backend. Backend-specific details (table names, FHIR paths) SHALL NOT appear in inputs or outputs.
3. Outputs SHALL identify patients only by `patient_ref`, never by medical record number.
4. THE module SHALL include at least one valid and one invalid example payload for every schema (eval E6).
5. Operations other than `verify_patient` SHALL accept only a `patient_ref` returned by a previous successful verification, and SHALL return `not_found` for any other value.

### Requirement 2: Patient verification

**User story:** As a solution consultant, I want the front door to verify a caller against EHR data before any self-service, so that the demo shows safe identity checks (step 1).

#### Acceptance criteria

1. WHEN `verify_patient` is called with the primary verification factors, THE module SHALL return exactly one of: `matched` (with `patient_ref`), `multiple_matches`, or `not_found`.
2. WHEN the primary factors match more than one record and disambiguation factors are supplied, THE module SHALL use them to narrow the match and return `matched` only if exactly one record remains.
3. WHEN a match is `multiple_matches` or `not_found`, THE module SHALL NOT return any patient data, and SHALL return a reason code that the flow can attach to the conversation.
4. THE module SHALL compare names ignoring case, surrounding whitespace and accents, and SHALL compare dates and postal codes exactly after normalizing their format.
5. Which factors are primary and which are disambiguation factors SHALL come from deployed configuration (sourced from the scenario pack), not from module code.
6. WHEN the scenario pack's persona and duplicate-match patients are loaded, `verify_patient` SHALL return `multiple_matches` for the persona's name and date of birth alone, and `matched` with the persona's `patient_ref` when her postal code is added.

### Requirement 3: DynamoDB backend

**User story:** As a solution consultant, I want the default EHR to be cheap to leave running and quick to deploy, so that I can keep a demo up between engagements.

#### Acceptance criteria

1. THE backend SHALL store FHIR R4-shaped records in DynamoDB, using on-demand capacity.
2. THE backend SHALL support `verify_patient` lookups without a table scan.
3. THE table SHALL be encrypted with a customer-managed KMS key and have point-in-time recovery off by default (demo-only, documented).
4. THE backend SHALL return each Slice 1 operation's result in under 1.5 seconds at p95, measured end to end through the data action during scripted calls (eval E12).
5. THE backend SHALL keep the original FHIR resources so that later backends and operations can use fields the Slice 1 operations don't.

### Requirement 4: Synthetic data loader

**User story:** As a solution consultant, I want one command that loads the demo patients, so that the EHR is ready without manual data entry.

#### Acceptance criteria

1. THE module SHALL provide a loader that reads FHIR bundles from a folder and writes them to the selected backend.
2. Loading the same bundles twice SHALL leave the backend in the same state as loading them once.
3. IF any resource in a bundle lacks the `HTEST` test-data tag, THEN the loader SHALL refuse to load that bundle and report its file name.
4. THE loader SHALL report how many patients and resources it loaded, without printing patient data.
5. THE loader SHALL work from a copy of the module folder, given a path to any folder of tagged bundles.

### Requirement 5: Genesys Cloud integration

**User story:** As a Genesys builder, I want the data actions created for me, so that I can call the EHR from an Architect flow or AVA tool without building the integration by hand.

#### Acceptance criteria

1. THE module SHALL create, with CX as Code, an AWS Lambda data actions integration and one data action per read operation, with input and output contracts consistent with the operation schemas.
6. WHERE write operations are enabled (a module variable, default off), THE module SHALL also create the write data actions. WHILE they are off, no Genesys data action SHALL be able to change a record.
2. THE module SHALL create an IAM role that only Genesys Cloud can assume for this org (cross-account trust with the org-specific external ID), allowed only to invoke the module's Lambda function.
3. THE Genesys org ID, Genesys Cloud AWS account and Region SHALL come from variables, not code.
4. WHEN a data action is called with an input that fails its schema, THE module SHALL return a validation error without calling the backend.
5. Data action outputs SHALL contain only the fields in the operation's output schema (minimum necessary).

### Requirement 6: Safety and logging

**User story:** As a reviewer, I want the EHR to be safe by default, so that the demo never models bad practice with health data.

#### Acceptance criteria

1. THE module SHALL log only safe fields (operation, outcome, reason code, `patient_ref`, durations) through the vendored `logs` helper. Logs SHALL contain no patient names, dates of birth, phone numbers, addresses or clinical text (eval E14).
2. THE Lambda function's IAM role SHALL allow only the DynamoDB and KMS actions the operations need, on the module's own table and key (eval E13).
3. Every AWS resource SHALL carry the `project`, `careconnect:module` and `careconnect:deployment` tags, and the Lambda log group SHALL be declared in Terraform with the KMS key and a retention period.
4. Verification failures SHALL be logged with a reason code but never with the factors the caller gave.

### Requirement 7: Deploy, outputs and teardown

**User story:** As a builder, I want to deploy and remove the module with one command each, so that I can try it without leaving cost behind.

#### Acceptance criteria

1. THE module SHALL deploy with `terraform apply` from `infra/`, either with variables from `scripts/params.py to-tfvars` or with a hand-written `terraform.tfvars` in a copied folder.
2. THE module SHALL publish the outputs other modules need (at least the data action IDs and the Lambda function name) to SSM Parameter Store under `/careconnect/<deployment>/08-ehr-data/`.
3. WHEN `terraform destroy` completes, THE teardown scan SHALL find no remaining resources for the module (eval E15). The KMS key MAY remain in `PendingDeletion`.
4. THE module SHALL pass the full module gate: E2 (copy-out), E6, E13, E14, E15, its step 1 tests in E5, and E1 and E19 for its README.

### Requirement 8: Blueprint README

**User story:** As a builder, I want the README to explain the pattern and how to adapt it, so that I can reuse it with my own data.

#### Acceptance criteria

1. THE README SHALL follow the module template, with all required sections.
2. "Adapt it to your use case" SHALL explain how to add an EHR operation and how to point the interface at a different backend.
3. "Cost" SHALL give the idle cost of the DynamoDB backend and note HealthLake's higher fixed cost as an option.
4. "Capability status" SHALL state that everything in this module is GA.

### Requirement 9: Write operations with confirmation (step 2, defined early)

**User story:** As a solution consultant, I want the EHR itself to refuse record changes the patient hasn't confirmed, so that the "no change without confirmation" rule holds no matter which flow or agent calls it.

#### Acceptance criteria

1. WHEN `prepare_medication_request` is called for a verified patient and one of their active medications, THE module SHALL check eligibility using rules from deployed configuration, and return either `not_eligible` with a reason code, or a plain-language summary of the change plus a `confirmation_id`. It SHALL NOT change any record.
2. WHEN `prepare_appointment` is called with a slot from `list_available_slots`, THE module SHALL check the slot is still open and return a summary plus a `confirmation_id`, without changing any record.
3. WHEN `confirm_change` is called with a valid `confirmation_id`, the same `patient_ref`, and `patient_confirmed: true`, THE module SHALL apply the change once and return the new record's reference.
4. IF `confirm_change` is called without `patient_confirmed: true`, with another patient's `patient_ref`, with an expired or used `confirmation_id`, or for a slot that was booked in the meantime, THEN THE module SHALL make no change and return a reason code.
5. A `confirmation_id` SHALL be usable once and SHALL expire after a configured time (default 10 minutes).
6. Records created by write operations SHALL be FHIR-shaped (MedicationRequest, Appointment), tagged `HTEST`, and linked to the patient.
7. Available slots SHALL be computed from a schedule in deployed configuration (sourced from the scenario pack) minus booked appointments, so slots never go stale.
8. Operation names and code SHALL stay use-case neutral (for example "medication request", not "refill"). Use-case wording and eligibility rules come from the scenario pack.

## Decisions (resolved 27 Oct 2026)

1. **Data actions live in module 08.** Module 08 owns the Lambda functions, the IAM role, the Genesys integration and the EHR data actions. Module 01 owns the inbound flow, verification steps, intent detection and routing, and calls 08's data actions.
2. **Module 08 creates its own KMS key**, so it deploys on its own. Module 12 governs keys across modules rather than owning them.
3. **Write operations are defined now** (Requirement 9): schemas, backend implementation and tests in Slice 1. Their Genesys data actions are off by default until module 03 uses them in Slice 4.
4. **Appointment slots** come from a schedule in the scenario pack.


---

# Slice 2: HealthLake and external FHIR backends

## Introduction (Slice 2)

Slice 2 adds the two other backends behind module 08's existing EHR interface (`src/ehr/backends/base.py`), as `BUSINESS_INTENT.md` Sections 6.1 and 5.5 describe: one EHR interface with three backends, DynamoDB by default, AWS HealthLake and an external FHIR R4 server as options. Every requirement must still pass on the default.

The pattern it teaches: *"Keep the EHR behind one interface. Put clinical records in a real FHIR store when you want one, but keep the safety-critical state (who's verified, what's been confirmed) where you can make it atomic."*

Facts checked on 28 Oct 2026:

- HealthLake: $0.27 per data store per hour (about $195 a month) while a data store exists, idle or not ([pricing](https://aws.amazon.com/healthlake/pricing/)). The service answers in us-west-2. The pinned AWS provider (`hashicorp/aws` 6.70.0) has no HealthLake resource; `hashicorp/awscc` has `awscc_healthlake_fhir_datastore`.
- Public HAPI FHIR R4 (`https://hapi.fhir.org/baseR4`): accepted a client-assigned, tagged synthetic Patient (PUT 201), returned it with its tags, found it by a deployment tag, and deleted it (200). Anyone can read what's written there.
- The operations already call only the interface; nothing in `operations.py` or the data action contracts changes.

Out of scope for Slice 2: SMART on FHIR authorization, Epic and Oracle Health sandboxes (fixed test patients, mostly read-only), bulk FHIR import, and HealthLake's integrated medical NLP.

## Glossary (Slice 2)

- **Records:** FHIR resources (Patient, MedicationRequest, Appointment and the rest of the synthetic bundles).
- **Control state:** verification lookups (hashed factors), sessions, pending confirmations, change guards, booked slots. Everything that makes verification private and two-step changes one-time.
- **Outbox:** a control-state item that holds a confirmed record until it's written to the FHIR store, so a failure between the two steps can be finished on retry.

## Requirements (Slice 2)

### Requirement 10: Backend selection

**User story:** As a solution consultant, I want to choose the EHR backend in the parameters file, so that I can show a real FHIR store without changing code.

#### Acceptance criteria

1. THE parameters file's `ehr.backend` (`dynamodb`, `healthlake`, `external_fhir`) SHALL select the backend; `params/capabilities.yaml` SHALL list all three as built.
2. Changing the backend SHALL need no change to flows, data actions, contracts or other modules (modules 01, 02 and later read only module 08's data action outputs).
3. EVERY operation SHALL return the same outputs on every backend for the same synthetic data, proven by running the same operation tests against each backend.
4. THE default SHALL stay `dynamodb`, and its idle cost SHALL not change.

### Requirement 11: Control state stays in DynamoDB

**User story:** As a reviewer, I want verification and one-time confirmation to work the same, safely, on every backend.

#### Acceptance criteria

1. ON every backend, verification lookups, sessions, confirmations, guards and booked slots SHALL be stored in module 08's DynamoDB table, encrypted with module 08's key.
2. Verification answers SHALL NOT be sent to the FHIR store: `verify_patient` SHALL keep matching on hashed factors in DynamoDB. Reads from the FHIR store SHALL be by resource ID or by patient reference only.
3. `confirm_change` SHALL stay one-time on every backend: the confirmation is consumed, the guard or slot is taken, and the record is queued in an outbox in one DynamoDB transaction; the record is then written to the FHIR store with a client-assigned ID; a retry after a failure in between SHALL finish the write and return `applied`, not create a second record.

### Requirement 12: HealthLake backend

**User story:** As a solution consultant, I want to show the EHR in AWS HealthLake, a managed FHIR R4 store, for audiences that ask about real FHIR.

#### Acceptance criteria

1. WHERE `ehr.backend` is `healthlake`, THE module SHALL create a HealthLake FHIR R4 data store encrypted with module 08's customer-managed key, tagged like every CareConnect resource.
2. THE functions SHALL call the data store's FHIR REST API signed with SigV4, with IAM permissions scoped to that data store and to the FHIR interactions they need (the read function reads only).
3. THE loader SHALL write the synthetic bundles to the data store, refusing untagged bundles as it does today, and SHALL build the verification lookups in DynamoDB.
4. THE README SHALL state the hourly cost prominently, that the data store costs the same idle or busy, how long creation and deletion take (measured in the sandbox), and to tear it down after the demo.
5. THE data action latency target (E12, p95 ≤ 1.5 s) SHALL be measured on HealthLake and reported.

### Requirement 13: External FHIR backend

**User story:** As a solution consultant, I want to point the EHR at a FHIR R4 server I already have, or at a public test server, using synthetic data only.

#### Acceptance criteria

1. WHERE `ehr.backend` is `external_fhir`, THE functions SHALL use `connectors.external_fhir.base_url`, with no credentials for public test servers, or a bearer token read from `connectors.external_fhir.credentials_secret_name` in Secrets Manager when set.
2. THE loader SHALL write resources with IDs namespaced by deployment (`cc-<deployment>-<id>`), rewrite references to match, and tag every resource with HTEST and the deployment, so CareConnect data can be found and removed on a shared server.
3. THE module SHALL provide a cleanup command that deletes every resource tagged with the deployment from the external server, and the README teardown SHALL include it (E15 can't scan an external server).
4. THE README and the connector page SHALL say, in the first lines, that public test servers are shared and readable by anyone, that only synthetic data may be sent, and that the public server may purge data at any time.
5. Requests to the external server SHALL time out within the data action budget, and a timeout SHALL fail the data action rather than return partial data.

### Requirement 14: Tests and gate

**User story:** As a reviewer, I want the three backends held to the same tests.

#### Acceptance criteria

1. THE operation tests SHALL run against the DynamoDB backend (moto) and against an in-memory FHIR server double that implements the FHIR interactions both FHIR backends use, so every operation and write path is tested on the FHIR code path without a network.
2. Opt-in sandbox tests SHALL load the synthetic data into each FHIR backend and run module 08's step 1 sandbox tests through Genesys Cloud data actions, plus a two-step write (prepare and confirm) and a retry of the same confirmation.
3. Module 08 SHALL pass its gate on every backend: E2, E6, E13, E14 (no patient data in logs), E15 (HealthLake data store removed; external server cleaned by the cleanup command), and its step 1 tests in E5.

## Decisions (Slice 2, 28 Oct 2026)

1. Control state stays in DynamoDB on every backend, with an outbox for the FHIR write.
2. `hashicorp/awscc`, pinned exactly, for the HealthLake data store only.
3. Backend code in module 08; connector page `connectors/external-fhir/README.md`; connector off by default.
4. The sandbox write test may create synthetic records on the public HAPI server; the cleanup command removes them.
5. HealthLake sandbox run approved (a few hours, about $1), torn down the same day.
6. SMART Health IT documented on the connector page as read-only (needs a matching scenario pack); not built in Slice 2.

## Open questions for review (Slice 2, answered above)

1. **Control state stays in DynamoDB on every backend** (Requirement 11). The alternative is storing sessions and confirmations as FHIR resources, but FHIR has no conditional multi-resource transaction that HealthLake and every external server support, so one-time confirmation couldn't be guaranteed, and verification would have to search the FHIR store with patients' names and birth dates. I recommend keeping control state in DynamoDB, with an outbox for the FHIR write. OK?
2. **A second Terraform provider for HealthLake.** The pinned AWS provider has no HealthLake resource. I propose adding `hashicorp/awscc` (Cloud Control, AWS-maintained), pinned exactly, used only for the data store. The alternative is creating the data store from a script outside Terraform, which breaks "one deploy, one teardown". OK to add awscc?
3. **Where the external FHIR code lives.** The contract says a module never imports from outside its folder, so the backend code has to be in module 08. I propose `connectors/external-fhir/README.md` as the connector page (free-tier limits, data warning, cleanup), with the code in module 08 and the connector off by default. OK?
4. **Writes to the public HAPI server.** The sandbox test for the two-step write would create a synthetic MedicationRequest and Appointment on the public server (visible to anyone; the cleanup command removes them). OK, or should external-FHIR writes be tested only against the in-memory double?
5. **HealthLake sandbox time and cost.** Creating and deleting a data store can take a while; I'll measure it. The sandbox run should cost about $1 (a few hours at $0.27). OK?
6. **SMART Health IT read-only fallback** (agreed earlier as a fallback): its sandbox has fixed patients, so CareConnect's synthetic patients can't be loaded and verification wouldn't find the persona. I propose documenting it in the connector page as "read-only, needs a matching scenario pack" and not building it in Slice 2. OK?
