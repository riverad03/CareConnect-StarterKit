# Design: 08-ehr-data (Slice 1)

Implements `requirements.md` in this folder. Builds on `00-foundations` (parameters, manifest, vendored helpers, checks).

## Overview

```mermaid
flowchart LR
  subgraph G[Genesys Cloud org]
    F[Architect flow / AVA tool] --> DA[EHR data actions<br>secure, contracts]
    DA --> I[AWS Lambda data actions integration<br>credential: role ARN]
  end
  subgraph A[AWS account]
    I -->|1. sts:AssumeRole<br>external ID = org ID| R[IAM role<br>lambda:InvokeFunction only]
    R -->|2. invoke| LR[Lambda ehr-read]
    R -.->|2. invoke, only when writes enabled| LW[Lambda ehr-write]
    LR --> T[(DynamoDB table<br>KMS CMK)]
    LW --> T
    LR --> CW[CloudWatch Logs<br>safe fields only]
    LW --> CW
    S[SSM /careconnect/dep/08-ehr-data/*]
  end
  L[loader.py on builder's machine] -->|FHIR bundles| T
```

Numbered flow (matches the README diagram):

1. A flow or AVA tool calls an EHR data action. Genesys validates the input against the action's contract and assumes the module's IAM role, using the org ID as the external ID.
2. The role can only invoke this module's Lambda functions. The read function serves lookups. The write function exists, but the role can't invoke it until writes are enabled.
3. The function validates the input again, runs the operation through the backend interface, and returns only the output contract's fields.
4. Business outcomes (`matched`, `not_found`, `not_eligible`) are normal responses the flow can branch on. Only malformed input and internal errors are data action failures.

## Repository layout

```
modules/08-ehr-data/
├── README.md
├── module.yaml
├── architecture.png            # exported from architecture.mmd
├── architecture.mmd
├── pytest.ini                  # pythonpath = src lib
├── infra/
│   ├── versions.tf             # pinned terraform, aws, genesyscloud, archive providers
│   ├── variables.tf
│   ├── main.tf                 # tags, account guard, locals
│   ├── kms.tf
│   ├── dynamodb.tf
│   ├── lambda.tf               # packages src/ + lib/ + schemas/ with archive_file
│   ├── iam.tf                  # function roles, Genesys trust role
│   ├── genesys.tf              # credential, integration, data actions
│   ├── ssm.tf                  # published outputs
│   ├── outputs.tf
│   └── terraform.tfvars.example
├── src/ehr/
│   ├── handler.py              # Lambda entry points: read_handler, write_handler
│   ├── operations.py           # one function per operation, backend-neutral
│   ├── validation.py           # small JSON Schema subset validator (no dependencies)
│   ├── matching.py             # normalization and lookup keys
│   ├── slots.py                # slot generation from the schedule
│   ├── fhir.py                 # build FHIR resources created by writes
│   ├── backends/base.py        # EhrBackend protocol
│   ├── backends/dynamodb.py
│   └── loader.py               # CLI: load FHIR bundles into the backend
├── lib/careconnect_lib/        # vendored: config, logs
├── schemas/                    # <operation>.input.schema.json, <operation>.output.schema.json
│   └── examples/
└── tests/
    ├── requirements.txt
    ├── test_matching.py, test_slots.py, test_validation.py
    ├── test_operations.py      # all operations against moto DynamoDB
    ├── test_handler.py         # entry points, errors, output contracts
    ├── test_logging.py         # no synthetic patient tokens in any log line (E14, unit level)
    ├── test_loader.py
    ├── test_contracts_genesys.py  # schemas use only the Genesys-compatible subset
    └── sandbox/test_step1.py   # E5 step 1 and E12, against a real deployment (opt-in)
```

## Component 1: EHR interface

### Operations

| Operation | Function | Input | Output |
|---|---|---|---|
| `verify_patient` | read | `factors` (object of factor name → value) | `status`: `matched` \| `multiple_matches` \| `not_found`; `patient_ref` (matched only); `reason_code` (otherwise); `needs_disambiguation` (bool) |
| `get_patient_context` | read | `patient_ref` | `status`; `first_name`; `preferred_language`; `active_medication_count`; `upcoming_appointment_count` |
| `list_active_medications` | read | `patient_ref` | `status`; `medications[]`: `medication_id`, `display`, `authored_on` |
| `list_available_slots` | read | `patient_ref`, `service_id`, optional `from_date` | `status`; `service_label`; `slots[]`: `slot_id` (includes the UTC start), `start_local`, `display` (max 10) |
| `prepare_medication_request` | write | `patient_ref`, `medication_id` | `status`: `ready` \| `not_eligible` \| `not_found`; `reason_code`; `summary`; `confirmation_id`; `expires_at` |
| `prepare_appointment` | write | `patient_ref`, `slot_id` | same shape as above |
| `confirm_change` | write | `patient_ref`, `confirmation_id`, `patient_confirmed` | `status`: `applied` \| `rejected`; `reason_code`; `record_id` |

Rules:

- **Opaque, short-lived `patient_ref`.** `verify_patient` creates a verification session and returns a random reference (`pr_` + 32 URL-safe characters). Other operations accept only a live session reference. That means the EHR can't be enumerated by guessing IDs, and a reference stops working after the session TTL (default 60 minutes). Patient FHIR IDs never leave the module. Medication and appointment record IDs are returned, but they only work together with a live `patient_ref` for the same patient.
- **No patient data on failed matches.** `multiple_matches` and `not_found` return only a status, a reason code and `needs_disambiguation`.
- **Minimum necessary outputs.** No date of birth, address, phone, identifiers or diagnoses appear in any output. `first_name` is included so the flow can greet the patient.
- **Use-case neutral names.** The "refill" wording and its eligibility rules come from the scenario pack (Requirement 9.8).

### Schemas

`schemas/<operation>.input.schema.json` and `.output.schema.json` are the single source of truth. The Lambda validates against them, the Genesys data action contracts are read from them, and CI checks their examples (E6).

They use a **portable subset** of JSON Schema that both draft 2020-12 and Genesys data action contracts accept: `type`, `properties`, `required`, `additionalProperties`, `enum`, `pattern`, `maxLength`, `minLength`, `items`, `maxItems`, `description`, `title`. `test_contracts_genesys.py` fails if a schema uses anything else. Genesys's exact contract rules are confirmed during the sandbox deploy, and the subset is adjusted if needed.

## Component 2: Lambda functions

- **Two functions:** `careconnect-<dep>-08-ehr-read` and `careconnect-<dep>-08-ehr-write`. Python 3.12 on arm64, 256 MB, with a 5 s timeout (Genesys requires Lambda data actions to finish within 20 s).
- **Routing:** each data action's request template wraps the input with the operation name, as `{"operation": "<name>", "input": <raw input>}`. Each function serves only its own operations and rejects any others. I still need to confirm the exact Genesys request-template syntax in the sandbox. The fallback is one data action per function with `operation` as a fixed input field.
- **Validation:** `validation.py` implements the schema subset in about 80 lines, so the package needs no third-party dependencies. The unit tests check it agrees with `jsonschema` on every example. Invalid input raises an error, which Genesys reports as a data action failure, and the backend isn't called (Requirement 5.4).
- **Output filtering:** before returning, the handler drops any field not in the output schema. A bug can't leak extra fields.
- **Packaging:** Terraform's `archive_file` builds the zip from `src/`, `lib/` and `schemas/`, using `dynamic "source"` blocks over `fileset()`. There's no build step and no pip. boto3 comes from the Lambda runtime.
- **Configuration:** passed as one environment variable, `EHR_CONFIG` (JSON, a few KB). It holds the verification factors, medication-request rules, appointment schedule, confirmation TTL and session TTL. The table name comes from `EHR_TABLE`. Both are read with the vendored `config` helper.

## Component 3: DynamoDB backend

One on-demand table, `careconnect-<dep>-08-ehr`, with `pk` and `sk` keys, TTL on `expires_at`, server-side encryption with the module's CMK, and point-in-time recovery off (demo-only).

| Item | `pk` | `sk` | Attributes |
|---|---|---|---|
| FHIR resource | `PATIENT#<patient_id>` | `RES#<Type>#<id>` | `resource_json` (FHIR JSON as text, which avoids DynamoDB number conversion), `rtype`, `status` |
| Lookup pointer | `PATIENT#<patient_id>` | `LOOKUPREF` | `lookup_key` (so a reload can remove a stale lookup) |
| Change guard | `PATIENT#<patient_id>` | `GUARD#MedicationRequest#<id>` | `record_id` (one pending request per medication) |
| Verification lookup | `LOOKUP#<hash of primary factors>` | `PATIENT#<patient_id>` | `disambiguation` (map of factor → hash) |
| Verification session | `SESSION#<patient_ref>` | `SESSION` | `patient_id`, `expires_at` |
| Pending confirmation | `CONFIRM#<confirmation_id>` | `CONFIRM` | `patient_ref`, `change_json`, `expires_at` |
| Booked slot | `SLOTS#<service_id>` | `<start_utc>` | `patient_id`, `record_id` (one partition per service, so open slots need one Query) |

- **Verification without a scan.** The loader writes a lookup item per patient, keyed by a SHA-256 of the normalized primary factor values joined in configured order. `verify_patient` queries that key and then compares disambiguation hashes in code. Hashing keeps raw names and dates out of keys, metrics and error messages. It isn't anonymization (dates of birth are guessable), and the README says so: demo-only, synthetic data.
- **Normalization (`matching.py`):**
  - Names: NFKD with combining marks removed, case-folded, keeping only letters and digits. "O'Keefe", "o keefe" and "OKEEFE" all match.
  - Dates: must be `YYYY-MM-DD`. The schema enforces the format, and the flow converts spoken dates.
  - Postal codes: digits only, first five for US.
- **Expiry:** sessions and confirmations carry `expires_at`. Reads check it themselves because DynamoDB TTL deletion can lag by up to 48 hours.
- **Changing factors:** if the configured primary factors change, re-run the loader. It rebuilds the lookup items.

## Component 4: Write operations

```mermaid
sequenceDiagram
  participant P as Patient (via AVA / flow)
  participant W as ehr-write
  participant T as DynamoDB
  P->>W: prepare_medication_request(patient_ref, medication_id)
  W->>T: read session, medication; check eligibility + pending requests
  W->>T: put CONFIRM#id (expires in 10 min)
  W-->>P: ready, summary, confirmation_id
  Note over P: Agent reads the summary to the patient and asks for a yes
  P->>W: confirm_change(patient_ref, confirmation_id, patient_confirmed=true)
  W->>T: transaction: delete CONFIRM#id (condition: exists, same patient_ref, not expired)<br>+ put new MedicationRequest
  W-->>P: applied, record_id
```

- **Eligibility** (from `steps/2-self-service.yaml`):
  - the medication must be active (`not_active`)
  - authored within `max_days_since_authored` (`too_old`)
  - no excluded term in the medication text (`needs_clinician`)
  - no pending request already based on it (`already_requested`)
- **One-time confirmation:** `confirm_change` runs a DynamoDB transaction. A conditional delete of the confirmation item (it must exist, belong to the caller's `patient_ref` and not be expired) runs together with the record write, so a confirmation can't be used twice.
- **Double booking:** appointment confirmation adds a conditional put on `SLOT#<service>#<start>` to the same transaction. If someone else booked the slot first, the transaction fails and the module returns `rejected` with `slot_taken`.
- **New records:**
  - MedicationRequest: status `draft` (pending a clinician, so it doesn't show up as a second active prescription), intent `order`, `basedOn` the original request, `authoredOn` set to now. A guard item in the same transaction allows only one pending request per medication.
  - Appointment: status `booked`, with `start`, `end` and `serviceType`.
  - Both are tagged `HTEST` and use `uuid4` IDs.
- **Slots (`slots.py`):** slots are computed on request, never stored as inventory. The function takes each service's weekly hours in the configured timezone (`zoneinfo`), cuts them into `duration_minutes` steps, and keeps slots between `min_notice_hours` and `booking_horizon_days`. It then removes slots that have a `SLOT#` item and returns the first 10. A `slot_id` is `<service_id>|<start_utc>`, and `prepare_appointment` recomputes it to check the slot is still valid.
- **Off by default:** the write function and its IAM permissions always deploy, because they cost nothing idle. The Genesys write data actions and the trust role's permission to invoke the write function are created only when `enable_write_operations = true`.

## Component 5: Loader

`python -m ehr.loader --bundles <dir>`, run from the module folder (or a copy of it).

- By default it reads the table name and `EHR_CONFIG` from `terraform -chdir=infra output -json`. `--table` and `--config-file` override them.
- It refuses any bundle in which any resource lacks the `HTEST` tag, naming the file (Requirement 4.3).
- It uses `BatchWriteItem` with full-item puts, so re-runs are idempotent. Before writing, it deletes the existing `LOOKUP#` items for each patient it loads, so changed factors don't leave stale lookups.
- It prints only counts: patients, resources and lookup items.
- From the repo, a wrapper reads the scenario pack from the parameters file: `uv run scripts/load_ehr.py params/<dep>.yaml`. A copied module just passes `--bundles`.

## Component 6: Infrastructure

### Variables

| Variable | Source | Default |
|---|---|---|
| `deployment_name`, `aws_region`, `aws_account_id` | parameters | — / — / `null` |
| `genesys_org_id` | parameters (`genesys.org_id`, new optional field) | required |
| `genesys_aws_account_id` | — | Genesys Cloud's published production account for core and satellite regions, per Genesys docs. A comment points to the docs and lists the Brandenburg and FedRAMP alternatives. The line carries `careconnect:allow-hardcoded` because the value is a documented vendor constant, not ours |
| `verification`, `medication_requests`, `appointments`, `confirmation` | scenario pack (new manifest key `scenario_inputs`) | `terraform.tfvars.example` shows complete values |
| `session_ttl_minutes` | — | `60` |
| `enable_write_operations` | — | `false` |
| `log_retention_days` | — | `7` |

The Genesys provider takes its credentials and region from the `GENESYSCLOUD_*` environment variables (`scripts/genesys_env.sh`).

### Foundations changes this needs

- **`params/schema.json`:** add an optional `genesys.org_id` (UUID pattern). It isn't a secret, but it's environment-specific, so it belongs in the parameters file.
- **Manifest schema and `params.py to-tfvars`:** add `scenario_inputs`, a map of Terraform variable name to `<file>#<dotted.key>` in the selected scenario pack, for example `verification: steps/1-front-door.yaml#verification`. `to-tfvars` resolves them from `scenario.pack`. Copied modules set the same variables by hand.

### IAM

| Role | Trusted by | Allows |
|---|---|---|
| `…-08-genesys-invoke` | Genesys account (`sts:AssumeRole`, condition `sts:ExternalId = genesys_org_id`) | `lambda:InvokeFunction` on the read function, plus the write function only when writes are enabled |
| `…-08-ehr-read` | `lambda.amazonaws.com` | `dynamodb:GetItem`, `dynamodb:Query` on the table. `dynamodb:PutItem` only when `dynamodb:LeadingKeys` matches `SESSION#*`. `kms:Decrypt`, `kms:Encrypt`, `kms:GenerateDataKey` on the module key via DynamoDB. Write to its own log group |
| `…-08-ehr-write` | `lambda.amazonaws.com` | `GetItem`, `Query`, `PutItem`, `DeleteItem`, `ConditionCheckItem` on the table (transactions use these). The same KMS and log permissions |

Every action is explicit (no wildcards, so `CKV_CC_1` and `CKV_CC_2` pass). The KMS key policy allows the account root, as AWS recommends, and allows CloudWatch Logs to use the key for this module's log groups. The exact KMS permissions DynamoDB needs from callers are confirmed in the first sandbox deploy and trimmed to the minimum.

### Genesys resources

- `genesyscloud_integration_credential`: `credential_type_name = "amazonWebServicesARN"`, with `ARN` set to the invoke role.
- `genesyscloud_integration`: `integration_type = "aws-lambda-data-actions"`, `intended_state = "ENABLED"`.
- `genesyscloud_integration_action` for each read operation (four), plus the three write operations when enabled.
  - Category `CareConnect EHR`, `secure = true`, so Genesys treats inputs and outputs as sensitive and keeps them out of flow execution data.
  - Contracts come from `file("../schemas/<op>.input.schema.json")`.
  - `config_request.request_url_template` is the function ARN, with the operation-wrapping template.
  - `config_response.success_template = "${rawResult}"`.

### Published outputs (SSM, standard tier)

`/careconnect/<dep>/08-ehr-data/`:

- `integration_id`
- `data_action_ids` (JSON map of operation → ID)
- `read_function_name`
- `write_function_name`
- `write_operations_enabled`

### Tags and logs

The provider's `default_tags` set `project`, `careconnect:module` and `careconnect:deployment`. Both log groups (`/aws/lambda/careconnect-<dep>-08-ehr-read` and `-write`) are declared in Terraform with the KMS key and 7-day retention, so `destroy` removes them. The KMS key uses a 7-day deletion window.

## Testing strategy

| Test | What it proves | Requirements | Eval |
|---|---|---|---|
| `test_matching.py` | Normalization; hashing is deterministic; factor order comes from config | 2.4, 2.5 | — |
| `test_operations.py` (moto) | Persona gives `multiple_matches` on name and DOB, `matched` with postal code; not-found returns no data; references expire; invalid references give `not_found`; every write path including double confirmation, wrong patient, expired, unconfirmed, slot taken and not eligible | 1.5, 2.1–2.6, 9.1–9.7 | E5 (unit) |
| `test_slots.py` | Weekly hours, timezone and DST, notice, horizon, booked slots removed | 9.7 | — |
| `test_validation.py` | Subset validator agrees with `jsonschema` on every example | 5.4 | E6 |
| `test_handler.py` | Routing, read function rejects write operations, invalid input raises, outputs filtered to schema | 1.2, 5.4, 5.5 | E6 |
| `test_logging.py` | Runs every operation and captures stdout; no name, DOB, phone, address, postal code or medication text from the synthetic data appears | 6.1, 6.4 | E14 (unit) |
| `test_loader.py` | Untagged bundle refused; idempotent; counts only | 4.1–4.5 | — |
| `test_contracts_genesys.py` | Schemas use only the portable subset | 5.1 | E6 |
| `tests/sandbox/test_step1.py` (opt-in, `CARECONNECT_SANDBOX=1`) | Calls the deployed data actions through the Genesys API's action-test endpoint, so the full Genesys → role → Lambda → DynamoDB path is exercised. Checks the step 1 outcomes and records p95 latency | 2.6, 3.4, 5.2 | E5, E12 |
| Repo checks | Terraform validate, Checkov, hardcoded and secret scans, isolation, drift, copy-out | 6.2, 6.3, 7.4 | E2, E13 |
| Release run | `terraform apply`, load, sandbox tests, `log_scan.py`, `terraform destroy`, `teardown_scan.py` | 7.1–7.3 | E14, E15 |

The sandbox and release runs need your Genesys org and AWS account, and they run from your machine.

## Decisions made in this design

| Decision | Choice | Why |
|---|---|---|
| Functions | Two (read, write), each routed by operation | Writes stay off at the IAM layer, not only in Genesys |
| `patient_ref` | Random, session-scoped, TTL | No enumeration; references expire with the conversation |
| Validation in Lambda | Small subset validator, no dependencies | Zip-only packaging; defense in depth after Genesys's own contract check |
| Slots | Computed on demand from the schedule | Never stale; no inventory to load |
| Confirmation | DynamoDB transaction with conditional delete | One-time use and race-free without extra services |
| Data actions | `secure = true` | Keeps patient values out of Genesys flow execution data |

## Verified in the sandbox (27 Oct 2026)

First deploy: Genesys Cloud org in usw2, AWS sandbox account in us-west-2.

1. **Contract keywords:** confirmed. Genesys accepted all four read contracts as written, including `additionalProperties`, `pattern`, `enum` and `maxItems`.
2. **Request template:** confirmed. `{"operation": "<op>", "input": ${input.rawRequest}}` reaches the Lambda function with the operation name. A missing operation would have failed every call.
3. **KMS permissions:** sufficient. Sessions were written and read through DynamoDB, and the CMK-encrypted environment decrypted. Not trimmed further: proving each action is needed would mean removing them one at a time against a live deploy.
4. **Secure data actions:** callable through `POST /api/v2/integrations/actions/{id}/execute` with a client-credentials token. That's what the sandbox tests use.

Results: 5 of 5 sandbox tests passed. `verify_patient` through Genesys Cloud measured p50 262 ms and p95 344 ms over 20 calls (target ≤ 1.5 s). The first call after deploy took about 1.1 s, which is a Lambda cold start. `log_scan.py` found no patient data in 97 log events (E14).

## Change (28 Oct 2026): web services transport by default

**Why:** in a managed sandbox account, an automated security control rewrote the Genesys invoke role's trust from Allow to Deny about 13 minutes after each create or update. That broke the AWS Lambda Data Actions path, and the choice was to keep the account and change the transport, not work around the control.

**What changed** (`genesys_transport`, default `web_services`):
- Genesys Cloud uses a **Web Services Data Actions** integration (`custom-rest-actions`) with a **User Defined** credential holding a generated API key. The credential goes under the integration's `basicAuth` key, whatever its type.
- Each data action POSTs `{"operation", "input"}` to an **API Gateway HTTP API** (`POST /read`, plus `POST /write` only when writes are enabled), with `x-careconnect-key: ${credentials.apiKey}`.
- The functions compare the key with Secrets Manager (`hmac.compare_digest`, cached for 5 minutes) before anything else. A missing or wrong key returns 401, invalid input 400 (field and rule only), and internal errors a generic 500.
- API Gateway has throttling (20 rps, burst 40) and KMS-encrypted access logs carrying request metadata only, with the data protection policy attached.
- `genesys_transport = "lambda"` keeps the original Lambda Data Actions plus cross-account role path. The credential and integration are keyed by transport, because Genesys can't change their type in place.
- Read actions are non-secure by default (`secure_read_actions`), because web messaging flows can't call secure data actions. Write actions stay secure.

**Verified:** no key or a wrong key gets 401 at the API, and `/write` returns 404 while writes are off. Module 08's sandbox tests pass 5/5 over HTTPS (p95 433 ms), and module 01's step 1 sandbox tests pass. The cross-account role no longer exists.


---

# Slice 2 design: HealthLake and external FHIR backends

Implements requirements 10–14 in `requirements.md`.

## Spike findings (sandbox, 28 Oct 2026)

| Question | HealthLake (us-west-2) | Public HAPI R4 |
|---|---|---|
| Create / delete time | ACTIVE after **3.0 min**; DELETED after **1.5 min** | n/a |
| PUT with a client-assigned ID | 201 (≈ 430 ms) | 201 |
| Read by ID | 200, ID and tags kept; p50 371 ms, max 437 ms over 10 calls (SigV4 via botocore, from a laptop) | 200, tags kept |
| Search by patient right after a write | Found on the **3rd try (≈ 6 s)**: search is eventually consistent | Found by tag |
| Delete | (data store deleted) | 200 |

Consequences for the design:
- Reads by ID are consistent; searches lag a few seconds after a write. Nothing safety-relevant depends on search: duplicate-refill guards and booked slots are in DynamoDB. A just-booked appointment can take a few seconds to show in `get_patient_context`'s count; the README says so, and the sandbox write test checks the new record by ID.
- Create and delete are fast enough that HealthLake fits a normal deploy and teardown; the README states the measured times.

## Overview (Slice 2)

```mermaid
flowchart LR
  OPS["operations.py<br/>(unchanged)"] --> IF["EhrBackend interface"]
  IF --> D["DynamoDbBackend<br/>records + control state"]
  IF --> F["FhirBackend"]
  F -->|"control state: lookups, sessions,<br/>confirmations, guards, slots, outbox"| D
  F -->|"records: read by ID, search by patient,<br/>PUT with client-assigned ID"| C["FhirClient"]
  C --> HL["HealthLakeTransport<br/>SigV4 (botocore)"]
  C --> EX["HttpTransport<br/>optional bearer token"]
  HL --> HLS[("AWS HealthLake data store<br/>KMS key 08")]
  EX --> HAPI[("External FHIR R4<br/>e.g. public HAPI")]
```

`operations.py`, the schemas, the data actions and module 01 don't change. Selection: `EHR_BACKEND` (`dynamodb` | `healthlake` | `external_fhir`) in the Lambda environment, from `ehr.backend`.

## Component 7: `FhirBackend` (`src/ehr/backends/fhir.py`)

Implements `EhrBackend` by composition:

| Interface method | Where |
|---|---|
| `find_candidates`, `create_session`, `get_session`, `has_guard`, `booked_starts`, `put_confirmation`, `get_confirmation` | delegated to the `DynamoDbBackend` (control state) |
| `get_resource(patient_id, type, id)` | `GET <base>/<type>/<id>`; returns the resource only if it's the patient itself or its `subject`/`patient` reference is `Patient/<patient_id>`, so one patient's session can't read another's record by guessing an ID |
| `list_resources(patient_id, type)` | `GET <base>/<type>?patient=<patient_id>&_count=100`, following `next` links up to 5 pages |
| `apply_change(...)` | outbox pattern below |
| `write_records(patient_id, resources)` (loader) | `PUT <base>/<type>/<id>` per resource |

**Outbox (Requirement 11.3):**

1. One DynamoDB transaction: conditional delete of `CONFIRM#<id>`; conditional put of the guard or slot (unchanged); put `OUTBOX#<confirmation_id>` (`patient_ref`, `patient_id`, `resource_json`, `expires_at` = 1 day). In place of the record item that the DynamoDB backend writes. `DynamoDbBackend.apply_change` gains `record_target: "table" | "outbox"`.
2. `PUT <type>/<id>` to the FHIR store with the record's client-assigned ID (PUT is idempotent).
3. Delete `OUTBOX#<confirmation_id>`.

If step 1 fails because the confirmation is gone, the backend reads `OUTBOX#<confirmation_id>`: if it exists for the same `patient_ref`, the earlier attempt committed but didn't finish, so it repeats steps 2–3 and returns normally (`applied`, same `record_id`). Otherwise `ChangeRejected` as today. If step 2 fails, the error propagates (the data action fails) and the retry finishes it.

**ID namespacing (external servers, Requirement 13.2):** with `FHIR_ID_PREFIX = "cc-<deployment>-"`, the loader rewrites every resource ID and every `"<Type>/<id>"` reference in the bundle (the synthetic bundles use only relative references: `Patient`, `Encounter`, `Condition`), and adds the tag `urn:careconnect:deployment|<deployment>`. Verification lookups store the prefixed patient ID, so the operations see one consistent ID. New records from `confirm_change` get the same prefix. HealthLake uses no prefix (the data store is the module's own).

## Component 8: `FhirClient` and transports (`src/ehr/fhir_client.py`)

Standard library plus botocore (in the Lambda runtime):

- `FhirClient(base_url, transport, timeout=3.0)`: `read`, `search`, `put`, `delete`, with `Accept`/`Content-Type: application/fhir+json`. 404 → `None`; 429/5xx retried once; other errors raise `FhirError(status, interaction)` without the body (bodies can echo patient data).
- `HealthLakeTransport(region)`: signs each request with `botocore.auth.SigV4Auth` (service `healthlake`) using the function's role credentials.
- `HttpTransport(token_secret_arn=None)`: adds `Authorization: Bearer <token>` when a Secrets Manager secret is configured (read once, cached 5 minutes like the API key); none for public test servers.
- Timeout 3 s per request: the functions keep their 5 s timeout, inside Genesys Cloud's data action limit; a timeout fails the data action (13.5).

## Component 9: Loader

`loader.load(backend, bundles, settings, prefix="")`:
- unchanged HTEST check (refuses untagged bundles before writing anything);
- `prefix` rewrite and deployment tag (external only);
- `backend.write_records(patient_id, resources)`: DynamoDB batch put (as today) or FHIR PUTs, Patient first;
- lookup items to DynamoDB in both cases.

New CLI flags, all defaulted from Terraform outputs: `--backend`, `--fhir-base-url`. New `--delete-external`: searches each resource type for `_tag=urn:careconnect:deployment|<dep>` and deletes dependents first, Patient last; prints counts only (Requirement 13.3). `scripts/load_ehr.py` passes the backend through.

## Component 10: Infrastructure

- `versions.tf`: add `hashicorp/awscc` pinned exactly (latest at build time, recorded in the lock file); `provider "awscc" { region = var.aws_region }`.
- `healthlake.tf` (`count = var.ehr_backend == "healthlake" ? 1 : 0`): `awscc_healthlake_fhir_datastore` named `careconnect-<dep>-08-ehr`, `datastore_type_version = "R4"`, `sse_configuration.kms_encryption_config = { cmk_type = "CUSTOMER_MANAGED_KMS_KEY", kms_key_id = module 08's key }`, explicit `tags` (awscc has no `default_tags`), no preload, `AWS_AUTH`.
- KMS key policy: allow HealthLake to use the key through grants (`kms:CreateGrant` with `kms:ViaService = healthlake.<region>.amazonaws.com`) for the account; the exact statement follows the HealthLake encryption guide and is confirmed by the data store reaching `ACTIVE`.
- IAM:
  - read role: `healthlake:ReadResource`, `healthlake:SearchWithGet` on the data store ARN; `kms:Decrypt` via HealthLake.
  - write role: the above plus `healthlake:UpdateResource`; `kms:Decrypt`, `kms:GenerateDataKey` via HealthLake; DynamoDB adds the `OUTBOX#` items it already can write.
  - external with a bearer token in Secrets Manager: `secretsmanager:GetSecretValue` on that one ARN only.
- Lambda environment: `EHR_BACKEND`, `FHIR_BASE_URL` (data store endpoint or `connectors_external_fhir_base_url`), `FHIR_ID_PREFIX`, optional `FHIR_TOKEN_SECRET_ARN`.
- Outputs: `ehr_backend`, `fhir_base_url`, `healthlake_datastore_id` (null unless HealthLake).
- Preconditions: `external_fhir` needs `base_url`; `healthlake` must not set `base_url`.

## Component 11: Parameters and capabilities

- `params/capabilities.yaml`: `ehr_backends.built: [dynamodb, healthlake, external_fhir]`; `connectors.built: [external_fhir]`.
- `params.py validate`: `ehr.backend: external_fhir` requires `connectors.external_fhir.enabled: true` and `base_url`.
- Module 08 manifest `parameters` add `ehr.backend`, `connectors.external_fhir.base_url`, `connectors.external_fhir.credentials_secret_name`; `connectors: [external_fhir]` (already listed).

## Component 12: `connectors/external-fhir/README.md`

First lines: public test servers are shared and readable by anyone, synthetic data only, data can be purged at any time. Then: tested server (HAPI R4 public), free-tier limits, how to point CareConnect at your own server (and a token secret), cleanup (`--delete-external`), and SMART Health IT, Epic and Oracle Health sandboxes as read-only options that need a scenario pack matching their fixed test patients (not built).

## Testing (Slice 2)

| Test | What it proves | Requirements |
|---|---|---|
| `tests/fhir_double.py` + parametrized `backend` fixture | Every existing operation test (verification, context, medications, slots, all write paths incl. double confirmation, wrong patient, expired, slot taken) runs on DynamoDB **and** on `FhirBackend` over an in-memory FHIR server | 10.3, 11, 14.1 |
| `test_fhir_backend.py` | Outbox: crash after the transaction, retry returns `applied` with the same record and writes once; cross-patient `get_resource` returns None; paging; prefix rewrite of IDs and references; deployment tag | 11.3, 13.2 |
| `test_fhir_client.py` | SigV4 headers present for HealthLake (botocore with fake credentials); bearer token for external; 404 → None; retry on 429; errors carry no body; timeout raises | 12.2, 13.1, 13.5 |
| `test_loader.py` additions | FHIR target writes Patient first; untagged refused before any write; `--delete-external` order and counts | 12.3, 13.3 |
| Sandbox, per FHIR backend | Load 20 patients; module 08's step 1 sandbox tests through Genesys data actions; prepare + confirm a refill, then retry the confirmation (`applied` once; the record exists once in the FHIR store); p95 latency; `log_scan` (E14); teardown (E15) and `--delete-external` | 12, 13, 14.2–14.3 |

Sandbox order: DynamoDB regression (unit only, Slice 1 sandbox already covers it), then external FHIR (HAPI, minutes), then HealthLake (data store create time measured), each torn down before the next.

## Decisions (Slice 2)

| Topic | Choice | Why |
|---|---|---|
| Control state | DynamoDB on every backend | One-time confirmation needs a conditional transaction; hashed lookups keep verification answers out of the FHIR store |
| FHIR write after commit | Outbox item + idempotent PUT + retry path | A crash between the two steps is finished on retry, never duplicated |
| Cross-patient reads | Checked against the session's patient | An ID guess can't read another patient's record |
| SigV4 | botocore from the Lambda runtime | No new packages in the function |
| HealthLake resource | `hashicorp/awscc`, pinned | The pinned AWS provider has no HealthLake resource; keeps one deploy and one teardown |
| External IDs | `cc-<deployment>-` prefix + deployment tag | Findable and removable on a shared server; no collisions |
