---
inclusion: always
---

# CareConnect technology rules

From `BUSINESS_INTENT.md` Sections 6.1 and 6.2. Items marked (proposed) are the working decision until reviewers confirm them.

## Stack

- **AWS code:** Python for Lambda functions and the AWS-hosted agent. Target a currently supported Lambda Python runtime (3.12 or later); don't use features that need a newer local Python without a note.
- **Client App (module 09):** TypeScript and React.
- **Infrastructure:** Terraform for both sides (proposed). CX as Code (`MyPureCloud/genesyscloud` provider) for Genesys, `hashicorp/aws` for AWS. One Terraform root per module in `modules/NN-name/infra/`. Pin provider versions.
- **CI:** GitHub Actions (proposed).
- **EHR backend (module 08):** one EHR interface with three backends. DynamoDB with FHIR-shaped records is the default. HealthLake and external FHIR R4 are options. Everything must work on the default.
- **Dependencies:** pin exact versions. Prefer the standard library and AWS SDK over new packages.

## Configuration

- One parameters file per deployment, validated against the schema in `params/` before every deploy.
- No hardcoded AWS account IDs, ARNs with account IDs, Regions, Genesys org IDs or object IDs in code or IaC. Read them from parameters or Terraform outputs. `scripts/check_hardcoded.py` enforces this; use the `careconnect:allow-hardcoded` marker only with a written reason.
- Secrets (Genesys OAuth client secret, connector credentials) go in AWS Secrets Manager, never in parameters files, code or Terraform state outputs.

## Security baseline

- Least-privilege IAM per function. No wildcard actions. Scope resources to the module's own resources.
- Customer-managed KMS key for all stored patient data (DynamoDB, S3, logs where supported).
- Every Bedrock call that includes patient context goes through the governed call helper, which applies the PHI guardrail.
- Tag every AWS resource `project=careconnect` and `careconnect:module=<NN-name>`.
- Log structured JSON. Log IDs and outcomes, never patient fields or transcript text.

## Capabilities that aren't GA

Each non-GA capability (Navigator, Orchestrator, AVA MCP connectivity, AVA A2A) has an adapter flag in the parameters file that defaults to the GA path. In v1, build the adapter seam and the GA path only. Don't implement against announced-but-unshipped APIs. Check Section 6.2 of `BUSINESS_INTENT.md` before starting each slice.

## Shared helpers

- `shared/` is the source of truth for small helpers: configuration, Genesys API client, EHR access, governed Bedrock calls, events, logging.
- A sync script copies the helpers a module uses into `modules/NN-name/lib/`. Never edit `lib/` copies by hand; edit `shared/` and re-sync. CI fails on drift.
- Keep helpers small and readable. If a helper only serves one module, it belongs in that module.
