# External FHIR R4 connector

> Part of [CareConnect](../../README.md). Optional and off by default. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

**Public test servers are shared and public.** Anything you write to them can be read by anyone and may stay there. Send only synthetic data from the scenario pack. Never point a CareConnect deployment that holds real patient data at a public server. Using real PHI needs BAAs with AWS and Genesys, HIPAA-eligible services, a server you're allowed to use for PHI, and your own compliance review.

## What it does

Module 08 ([`modules/08-ehr-data`](../../modules/08-ehr-data/README.md)) normally keeps clinical records in its own DynamoDB table. With this connector, the EHR functions read and write records on a FHIR R4 server instead. Genesys Cloud data actions, operations and contracts don't change.

Verification lookups (hashed factors), sessions and confirmations stay in module 08's DynamoDB table, so names and birth dates are never sent to the server as search parameters. See "EHR backends" in the module 08 README.

The code lives in module 08 (`src/ehr/fhir_client.py`, `src/ehr/backends/fhir.py`). This folder is documentation only: there's nothing to deploy separately.

## Turn it on

In your parameters file:

```yaml
ehr:
  backend: external_fhir
connectors:
  external_fhir:
    enabled: true
    base_url: https://hapi.fhir.org/baseR4
    # credentials_secret_name: careconnect/<deployment>/fhir-token   # only if your server needs a token
```

Then regenerate tfvars, apply module 08 and load the scenario pack:

```bash
uv run scripts/params.py validate params/<deployment>.yaml
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 08-ehr-data
terraform -chdir=modules/08-ehr-data/infra apply
uv run scripts/load_ehr.py params/<deployment>.yaml
```

`params.py validate` refuses `ehr.backend: external_fhir` unless the connector is enabled and has a `base_url`, and refuses a `base_url` when the backend is something else.

## How records are kept apart on a shared server

Every record this deployment writes gets:

- the ID prefix `cc-<deployment>-` (for example `cc-demo-p-001`), applied to resource IDs and to relative references such as `Patient/...`;
- the tag `urn:careconnect:deployment|<deployment>` in `meta.tag`, alongside the `HTEST` tag every scenario pack resource already carries.

Records are written with PUT and a client-assigned ID, so loading again updates the same records instead of creating copies.

## Using your own server

- Any FHIR R4 server that supports read, update with a client-assigned ID (PUT), search by `patient` and `_tag`, and delete.
- HTTPS only.
- **Bearer token (optional):** create a Secrets Manager secret whose value is the token, in the same Region as module 08, and set `credentials_secret_name`. The functions read it at runtime (cached for 5 minutes) and send `Authorization: Bearer <token>`. CareConnect doesn't obtain or refresh tokens; for OAuth servers, refresh the secret value yourself. If the secret uses a customer-managed KMS key, also allow the module 08 roles to decrypt with it.
- The functions reach the server over the internet (no VPC). Each request times out after 3 seconds with one retry.

## Cleanup

Delete this deployment's records from the server **before** destroying module 08 (the command reads module 08's Terraform outputs):

```bash
cd modules/08-ehr-data
PYTHONPATH=src:lib python3 -m ehr.loader --delete-external
```

It searches by the deployment tag, deletes only resources whose ID has the deployment's prefix, dependents first and patients last, and prints counts only.

## Limits of the HAPI public server (tested October 2026)

- Shared by everyone, purged without notice, no SLA. A demo can fail because the server is slow or down.
- Search results can lag writes by a few seconds.
- Rate limits aren't published; the client retries once on 429 and 5xx.

## Other servers

| Server | Status |
|---|---|
| HAPI FHIR public R4 (`https://hapi.fhir.org/baseR4`) | Tested |
| SMART Health IT sandbox | Not built. Read-only, so it would need a scenario pack whose patients already exist there |
| Epic, Oracle Health and other vendor sandboxes | Not built. Read-only sandboxes with their own patients and OAuth flows |
| Your own FHIR R4 server (HAPI, Microsoft, Google, etc.) | Should work with the requirements above; not tested |
