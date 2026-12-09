# 11 · Lakehouse insight loop

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Land Genesys Cloud conversation data in your own data lake on a schedule, keep only the fields the analysis needs, and query it with Athena.**

Every hour, a Lambda function asks Genesys Cloud's analytics API for recent conversations. It keeps a handful of facts per conversation: channel, the front door's intent and verification, why the conversation went to a person, how each flow ended, and counts and durations. It writes them to S3 as one JSON row per conversation. Three ready-made Athena queries show how often the AVA resolves requests on its own, why conversations go to a person, and how flows end. A short checklist turns findings into reviewed changes to the AVA.

Patterns worth copying:
- **Minimum data at the edge.** The function maps each conversation in memory and writes only allowlisted fields, validated against a schema. Raw responses, message text, free-text summaries, names and phone numbers never reach S3.
- **Swappable source, stable table.** One parameter (`insights.source`) picks where data comes from. Both sources write the same curated table, so the queries don't change when the source does.
- **No idle compute.** A Glue table with partition projection (no crawler), Athena billed per query, and one Lambda run per hour.

**Where Genesys meets AWS:** [`infra/lambda.tf`](infra/lambda.tf#L3-L5), where the ingest function calls Genesys Cloud's analytics API with module 12's OAuth client and writes the minimum fields to the lake.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

Step 8, the Lakehouse insight loop. It reads what steps 1 to 4 leave on each conversation: module 01's `careconnect.*` participant data (intent, verified, journey step, reason code) and module 03's handoff category and route. It works without those modules, but the intent and handoff columns are then empty.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph G["Genesys Cloud org"]
    API["Analytics API<br/>details jobs (older) · details query (recent)<br/>(Lakehouse extraction later)"]
    CA["Conversations API<br/>careconnect.* attributes"]
  end
  subgraph A["Your AWS account"]
    S["EventBridge Scheduler<br/>hourly"] -->|"1"| L["Lambda 11-ingest"]
    L -->|"2. job or query, page results<br/>(OAuth client from module 12, read-only)"| API
    L -->|"2b. recent conversations only"| CA
    L -->|"3. minimum fields only<br/>one JSON row per conversation"| B[("S3 data lake (KMS)<br/>curated/dt=day/")]
    GL["Glue Data Catalog<br/>table conversations<br/>partition projection"] -.-> B
    W["Athena workgroup<br/>encrypted results, 1 GB scan limit"] -->|"4. ready-made queries"| GL
    W --> R[("S3 results/ (KMS)")]
    L --> CW["CloudWatch Logs<br/>counts and windows only"]
  end
  P["Person reviews findings<br/>pull request to the scenario pack"] -->|"5"| W
```

1. EventBridge Scheduler invokes the ingest function every hour (`insights.schedule`).
2. The function fetches the conversations of the last 3 hours (`insights.lookback_hours`) from the analytics API. Rows are kept `insights.curated_retention_days` days (default 30), and the table's partition projection covers the same days. Query results are kept `insights.results_retention_days` days (default 7). Genesys Cloud has two ways to fetch conversations, and the function uses both:
   - **Details jobs** are for history. They only see conversations up to their data availability date (`GET .../details/jobs/availability`), which is hours to a day or two behind. The function creates a job for any part of the window older than that date, waits for it, and pages through the results. Backfills use this.
   - **The details query** sees conversations straight away but leaves out participant attributes. For the part of the window after the availability date (the usual case for the hourly run), the function pages through the query and reads each conversation's `careconnect.*` attributes from the conversations API (2b), keeping only those keys.

   **This is where Genesys Cloud and AWS meet:** the function calls Genesys Cloud with module 12's OAuth client, read-only. Genesys Cloud pushes nothing, and the module creates nothing in Genesys Cloud.
3. Each conversation becomes one curated row (see below), written to `curated/dt=<day>/<conversation_id>.json` and encrypted with the module's KMS key. The same conversation always gets the same key, so overlapping runs update rows instead of duplicating them.
4. Athena reads the rows through a Glue table and runs the three saved queries in the module's workgroup. Results are encrypted, and each query may scan at most 1 GB.
5. A person reads the results and proposes changes to the scenario pack through a reviewed pull request (see [Turn findings into AVA changes](#turn-findings-into-ava-changes)).

**The curated row** ([`schemas/curated_conversation.schema.json`](schemas/curated_conversation.schema.json)):
- conversation ID, start and end times, channel;
- intent, verified, journey step and reason code (module 01), and handoff category and route (module 03);
- whether a queue or an agent was reached, and `contained`, which is neither;
- bot interactions, time in flow, time in queue;
- each flow's name, type, exit reason and transfer type.

It never holds message or transcript text, the AVA's handoff summary, the patient reference, participant names or contact details.

## Prerequisites

**Genesys Cloud org:** an OAuth client (client credentials) with `analytics:conversationDetail:view` that can also read conversations (`GET /api/v2/conversations/{conversationId}`, as modules 02 and 06 do). Module 12's client works if its role includes them (the Developer and admin roles do). The Lakehouse source also needs the org's Lakehouse data extraction product and `analytics:datawarehouse:view`.

**AWS account:** permissions to create Lambda, EventBridge Scheduler, S3, Glue, Athena, KMS, IAM, SSM and CloudWatch Logs resources.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2, uv.

**Other modules:** 12-governance (the Genesys OAuth secret and its key), or set the Terraform variables `genesys_secret_arn` and `genesys_secret_kms_key_arn` yourself. Modules 01 and 03 are optional: they put the intent and handoff fields on conversations.

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown.

**From the CareConnect repo**, with a parameters file:

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 11-lakehouse-analytics
terraform -chdir=modules/11-lakehouse-analytics/infra init
terraform -chdir=modules/11-lakehouse-analytics/infra apply
```

**From a copy of this folder:**

```bash
cp infra/terraform.tfvars.example infra/terraform.tfvars   # then edit it
terraform -chdir=infra init
terraform -chdir=infra apply
```

Apply takes about a minute. The first scheduled run is up to an hour later. To ingest now, invoke the function with a window:

```bash
aws lambda invoke --function-name "$(terraform -chdir=infra output -raw ingest_function_name)" \
  --cli-binary-format raw-in-base64-out --payload '{"start": "2026-11-17T00:00:00Z", "end": "2026-11-17T23:59:00Z"}' out.json && cat out.json
```

## Try it

1. Chat with the assistant (module 01's test page): one refill you complete, and one where you mention chest pain.
2. Wait a minute, then invoke the ingest function for the last hour (see Deploy). The result shows how many rows it wrote, and how many came from details jobs (`from_jobs`) and from the details query (`from_query`). For a window this recent, expect them all from the query.
3. In the Athena console, choose the workgroup `careconnect-<deployment>-11`, open **Saved queries**, and run "CareConnect ava containment". Your refill counts as contained under `prescription_refill`. Run "CareConnect escalation reasons": the chest-pain chat appears under `red_flag`, routed to `nurse_line`.
4. Run "CareConnect flow outcomes" to see how each flow ended.

Automated version: `uv run --with websockets==15.0.1 scripts/release/e5_step8.py --deployment <deployment> --region <aws-region> --genesys-region <genesys-region>`. It runs three scripted chats, invokes ingest for their window, runs the queries and checks the counts.

## Try it on its own

**Try set:** the foundation (12 and 08) plus module 11. Module 11 reads only module 12 (the Genesys Cloud secret, its key and the log policy).

Deploy the try set (it skips modules already deployed and asks before each apply):

```bash
uv run scripts/try.py 11-lakehouse-analytics --params params/<deployment>.yaml
```

Send sample input, from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m ingest.try_it --deployment <deployment> --region <aws-region> [--query ava_containment] [--wait 60]
```

The driver stands in for the hourly ingest, so you can see the lake and the queries without conversations in your org. It builds three rows from `schemas/examples/curated_conversation.*.json` (synthetic, no patient data) with new conversation IDs and times in the last hour, filters and validates them against `curated_conversation` as the ingest function does, and writes them to `s3://<lake_bucket>/curated/dt=<day>/` (the bucket's default encryption with the module's KMS key applies). Then it runs one named query (`ava_containment`, `escalation_reasons` or `flow_outcomes`) in the module's workgroup. Expected output: `wrote 3 rows to s3://.../curated/dt=<today>/`, the three conversation IDs, and `query ava_containment: SUCCEEDED, N result rows`. Open the same query in the Athena console (workgroup `careconnect-<deployment>-11`, Saved queries) to see the results. It prints IDs and counts only.

The sample rows stay in the lake until the curated retention expires them (`insights.curated_retention_days`) or `terraform destroy` empties the bucket. To remove them sooner, delete the three objects by the IDs printed.

**Billable while deployed:** the KMS key (about $1 a month, see Cost). A query scans kilobytes, a fraction of a cent.

**Participant data it reads:** `careconnect.intent`, `verified`, `journey_step`, `reason_code` (module 01) and `careconnect.handoff_category`, `handoff_route` (module 03), from the conversations it ingests. The driver's rows already carry them.

## Adapt it to your use case

- **Other facts:** add a field to `schemas/curated_conversation.schema.json`, to `curate()` in `src/ingest/mapping.py`, and to the Glue columns in `infra/athena.tf`. A test checks that the last two match the schema. Keep to IDs, categories, counts and times.
- **Other questions:** add a `.sql` file under `infra/queries/` and a line to `local.queries` in `infra/athena.tf`. Read only the curated table, and keep the `dt >=` filter so a query scans days, not the whole lake.
- **Another source:** implement a class in `src/ingest/sources.py` that yields conversations in the analytics details shape, and add it to `SOURCES`. The Lakehouse source is the planned one (below).

## Teardown

```bash
terraform -chdir=infra destroy
```

This removes the schedule, the function and its role and log group, the Glue database and table, the Athena workgroup with its query history, the data lake with every row and result (`force_destroy`), and the SSM parameters. The KMS key is scheduled for deletion after 7 days. Tear this module down before module 12. Confirm nothing is left:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module 11-lakehouse-analytics
```

## Cost

Idle cost is about **$1 per month**, for the KMS key. S3 storage for demo volumes is a fraction of a cent. Glue Data Catalog stays in its free tier at one table. Athena bills per query, at $5 per TB scanned, and these queries scan kilobytes. Lambda and EventBridge Scheduler stay within their free tiers at one run per hour.

QuickSight isn't deployed, because it has a per-user monthly cost. To chart these results, create an Athena data source in QuickSight on the workgroup `careconnect-<deployment>-11`.

## Capability status

| Capability | Status | Path in this module |
|---|---|---|
| Genesys Cloud analytics conversation details jobs and details query, conversations API | GA | Built: `insights.source: details_jobs` (default) |
| Genesys Cloud Lakehouse data extraction | GA; needs the org's Lakehouse product | Planned: `insights.source: lakehouse`, refused until built |
| EventBridge Scheduler, S3, Glue, Athena | GA | Used directly |

**Why details jobs for now:** step 8 is specified on Lakehouse extract files, but the sandbox org isn't licensed for Lakehouse data extraction. Its permission isn't in the org's permission catalog. The analytics details APIs give the same conversation facts today. They cost one conversations API call per recent conversation (for the attributes), which is fine at demo volume; at production volume, use Lakehouse.

**Switching to Lakehouse:**
1. Write `LakehouseSource`. It lists files with `GET /api/v2/analytics/dataextraction/downloads/metadata`, downloads them through `POST .../downloads/bulk` signed URLs before they expire after 72 hours, and maps their rows to the curated row.
2. Allow `lakehouse` in `params/capabilities.yaml` and the variable's validation.
3. Grant `analytics:datawarehouse:view`.

The table, queries and checklist stay the same.

**Demo-only shortcuts:**
- No S3 versioning or access logs; the data can be re-ingested.
- No VPC for the function.
- `force_destroy` on the bucket and workgroup.
- The scheduler retries twice and has no dead-letter queue; the overlapping window covers missed runs.

In production, add versioning and access logs, keep data per your retention policy, and alarm on failed runs.

## Optional connectors

None.

## Related Genesys blueprints

- [Analytics Integration Guide](https://developer.genesys.cloud/analyticsdatamanagement/analytics/integration-guide) (choosing between query, jobs and extraction).
- [Data Extraction API](https://developer.genesys.cloud/analyticsdatamanagement/analytics/extraction/) (Lakehouse).
- [Query your API usage using the Genesys Cloud CLI and analyze it with AWS S3/Athena](https://developer.genesys.cloud/blueprints/usage-api-blueprint/).

## Turn findings into AVA changes

The queries point at things to look at; a person decides what to change. Every change goes through a pull request someone reviews, then a redeploy of the module that reads the field. Rerun that step's tests (E7 for self-service, E8 for triage) before merging. Nothing in this module changes the AVA or flows automatically.

| You see | It may mean | Look at (in the CareConnect scenario pack) | Redeploy |
|---|---|---|---|
| Low containment for one intent | The AVA struggles with that task | The AVA's instructions and that tool's wording: `steps/2-self-service.yaml#ava` | 03 |
| Many contained rows in "flow outcomes" ending with `USER_EXIT` in the AVA's bot flow | Patients leave before the assistant helps | The front door's prompts and the AVA's greeting: `steps/1-front-door.yaml#prompts` | 01, 03 |
| Many `out_of_scope` handoffs | Patients ask for things the AVA doesn't do | Whether to add a tool or intent, or improve routing for it: `steps/2-self-service.yaml#self_service` | 03, 01 |
| Many `intent_needs_person` or `not_understood` reason codes | The front door misreads requests | The intent samples: `steps/1-front-door.yaml#intents` | 01 |
| A flow exiting with `ERROR` | A data action or flow step is failing | The flow and the data action behind it (module logs) | the module that owns the flow |
| Many `red_flag` handoffs | Expected for symptoms; check they reach the Nurse Line quickly | The route and the nurses' queue | — |

Containment here means "no queue and no agent", among verified conversations that module 01 handed to the AVA (`journey_step = '2'`). It also counts a patient who left without help; the flow outcomes query shows those as user exits. `bot_interactions` is only filled for rows from details jobs (the details query doesn't return it), so the queries don't rely on it.
