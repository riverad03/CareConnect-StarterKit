# Optional connectors

Integrations with third-party systems (for example ServiceNow, or an external FHIR R4 server). Every connector is optional and off by default. CareConnect runs end to end with only a Genesys Cloud org and an AWS account.

Each connector folder has its own README with prerequisites, deploy, teardown and the limits of the free developer tier it was tested on.

| Connector | What it does | Code |
|---|---|---|
| [external-fhir](external-fhir/) | Module 08's records on an external FHIR R4 server (for example HAPI) | In module 08 (a backend) |
| [servicenow](servicenow/) | Step 3 benefits cases open in ServiceNow (Table API) | Its own function and Terraform root (`connector.yaml`) |

A connector with its own code has a `connector.yaml` (helpers, outputs, parameters), `infra/`, `src/`, `tests/` and a generated `lib/`, like a module. The repo checks (helper sync, isolation, contracts, Terraform, Checkov, tests and copy-out) cover it the same way.
