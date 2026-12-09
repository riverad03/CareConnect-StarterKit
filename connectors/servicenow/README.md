# ServiceNow connector (benefits cases)

> Part of [CareConnect](../../README.md). Optional and off by default: CareConnect runs end to end without it. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered. Don't connect a ServiceNow instance that holds real data.

## What it does

When a patient confirms a benefits case in step 3 (a person follows up on a prior authorization check), module 08 opens a FHIR `Task` in the EHR stand-in. With this connector on, module 08 first has this connector open the case in ServiceNow. The `Task` then keeps the ServiceNow number, and `confirm_change` returns that number as its `record_id`.

```
Module 08 write function ──lambda:InvokeFunction──▶ careconnect-<d>-servicenow-case ──HTTPS, Basic auth──▶ ServiceNow Table API
   (confirm_change, case)                                                                  POST /api/now/table/incident
```

**This is where AWS meets ServiceNow:** one Lambda function calls the Table API (see the REST API reference on the [ServiceNow Developer site](https://developer.servicenow.com)) over HTTPS with the user and password from Secrets Manager.

- **What ServiceNow gets:** the case label, the procedure and plan labels (fictional), the check's result, the Genesys Cloud conversation ID, and "CareConnect demo, synthetic data". No name, date of birth, record ID or patient reference. A person looks the patient up in the EHR stand-in. The function also refuses any label that looks like a date, a phone or record number, an email address or a patient reference.
- **One case per confirmation:** module 08 writes the case to the EHR first (which consumes the patient's confirmation), then calls this connector. A hash of the confirmation ID goes in the record's `correlation_id`; the confirmation itself never leaves AWS. A retry first looks for that key and returns the existing record instead of opening a second one.
- **Which table:** `incident` by default, because every instance has it. Use `sn_customerservice_case` if your instance has Customer Service Management (`connectors.servicenow.table`).

## Prerequisites

1. **A ServiceNow instance you may use for demos.** The free [Personal Developer Instance (PDI)](https://developer.servicenow.com) works:
   - Sign up for the ServiceNow Developer Program and request an instance. You get a URL like `https://dev12345.service-now.com`.
   - **Hibernation:** a PDI hibernates when it isn't used, and a hibernating instance doesn't answer API calls. Wake it from the developer portal before a demo.
   - **Reclamation:** since 11 July 2026, ServiceNow reclaims a PDI that is at least 90 days old and hasn't had a direct login to that instance for 10 days. Logging in to the developer portal doesn't count. Log in to the instance itself, and treat it as disposable.
2. **A user for CareConnect.** In the instance, open **User Administration > Users** and create a user (for example `careconnect.demo`) with a password. Tick **Web service access only**, and give it the `itil` role, which can read and create incidents. For `sn_customerservice_case`, give it `sn_customerservice_agent` instead.
3. **Modules:** 08-ehr-data with the step 3 scenario inputs. Module 04 and module 03 provide the conversation that leads to a case.

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown.

1. Turn the connector on in your parameters file:

   ```yaml
   connectors:
     servicenow:
       enabled: true
       # table: sn_customerservice_case        # optional, needs Customer Service Management
       # credentials_secret_name: my/secret    # optional, an existing secret instead of a new one
   ```

2. Deploy the connector, then store the credentials:

   ```bash
   uv run scripts/params.py to-tfvars params/<deployment>.yaml --module connectors/servicenow
   terraform -chdir=connectors/servicenow/infra init
   terraform -chdir=connectors/servicenow/infra apply

   # Put the instance URL, user and password in the secret. Type the password at the
   # prompt so it isn't in your shell history.
   read -rs SN_PASSWORD
   aws secretsmanager put-secret-value --region <aws-region> \
     --secret-id "$(terraform -chdir=connectors/servicenow/infra output -raw secret_arn)" \
     --secret-string "$(jq -n --arg p "$SN_PASSWORD" '{instance_url: "https://dev12345.service-now.com", username: "careconnect.demo", password: $p}')"
   unset SN_PASSWORD
   ```

3. Re-apply module 08, so its write function uses the connector:

   ```bash
   uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 08-ehr-data
   terraform -chdir=modules/08-ehr-data/infra apply
   ```

**From a copy of this folder:** copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars`, then `terraform -chdir=infra init && terraform -chdir=infra apply`, and store the secret as above. In your copy of module 08, set `connectors_servicenow_enabled = true`.

## Try it

1. **The function on its own.** Invoke it with a made-up case:

   ```bash
   aws lambda invoke --region <aws-region> --function-name careconnect-<deployment>-servicenow-case \
     --cli-binary-format raw-in-base64-out --payload "$(cat connectors/servicenow/schemas/examples/open_case.input.ok.json)" out.json && cat out.json
   ```

   You should see `{"status": "created", "case_number": "INC..."}`, and the record in ServiceNow under **Incident > All** with "CareConnect demo, synthetic data" in its description. Run the same command again: you get `"status": "existing"` and the same number.
2. **In the journey.** Chat as a verified patient, ask whether a procedure needs approval, and say yes to having a person follow up. A new record appears in ServiceNow with the conversation ID, and module 08's `Task` holds its number.

Automated version: `tests/` checks the request mapping, Basic auth, de-duplication and the refusals with faked HTTP (`pytest` from this folder). The live check against an instance is manual, as above.

## Teardown

Re-apply module 08 with `connectors.servicenow.enabled: false` first, so it stops calling the connector. Then:

```bash
terraform -chdir=connectors/servicenow/infra destroy
uv run scripts/release/teardown_scan.py --deployment <deployment> --module servicenow
```

This removes the function, its role and log group, the secret (immediately, no recovery window) and the SSM parameters. The KMS key is scheduled for deletion after 7 days. Records already opened in ServiceNow stay there; delete them in the instance if you want, or let the PDI be reclaimed.

## Cost

About **$1.40 per month** in AWS: the KMS key ($1) and the secret ($0.40). Lambda costs nothing at demo volume. A Personal Developer Instance is free.

## Limits and production notes

- **Demo-only:** Basic auth with a dedicated user. In production, use OAuth (ServiceNow's OAuth API endpoint, or mutual TLS), a secured network path, and rotation of the credential.
- The function reaches the instance over the internet (no VPC).
- AgentCore Identity's API key or OAuth credential providers would be the path if the agent itself called ServiceNow. Here module 08 calls it after the patient confirms, so the agent never holds ServiceNow credentials.
- Tested with faked HTTP only. A live test on a ServiceNow PDI is still to come, so treat the table and role names above as the first thing to check if a call fails (a 403 usually means a missing role).
