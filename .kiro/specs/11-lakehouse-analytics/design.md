# Design: 11-lakehouse-analytics (Slice 5)

> Status: approved 17 November 2026. Requirements approved ("yes, lets go"): every open question takes its recommended option.
> Revised 17 November 2026 after the sandbox run (Section 10): the `details_jobs` source splits each window at the jobs API's data availability date and serves the recent part from the details query. Option 1 was chosen.

## Overview

```
EventBridge Scheduler (hourly)
  └─▶ λ 11-ingest
        source = details_jobs (now)                                 source = lakehouse (when the org has it; refused until built)
          GET .../details/jobs/availability ─▶ dataAvailabilityDate (A)    GET .../dataextraction/downloads/metadata
          older than A: POST .../details/jobs, poll, cursor pages          POST .../downloads/bulk ─▶ signed URLs
          newer than A: POST .../details/query (pages of 100)
                        + GET /api/v2/conversations/{id} (careconnect.* attributes only)
                      │                                                   │
                      └──────── map in memory: minimum fields only ───────┘
                                          │  validate (curated_conversation.schema.json)
                                          ▼
              S3 (KMS)  curated/dt=YYYY-MM-DD/<conversation_id>.json      one JSON object per conversation
                                          │
              Glue Data Catalog table `conversations` (partition projection on dt, JSON SerDe)
                                          │
              Athena workgroup careconnect-<d>-11 (results s3://…/results/, SSE-KMS)
                named queries: ava_containment · escalation_reasons · flow_outcomes
```

**This is where Genesys Cloud and AWS meet:** the ingest function calls Genesys Cloud's analytics API with module 12's OAuth client (read-only) and writes to the data lake in your account. Nothing is pushed from Genesys Cloud, and the module has no Genesys Cloud resources.

## 1. Parameters (`params/schema.json`, new `insights` block)

| Parameter | Default | Meaning |
|---|---|---|
| `insights.source` | `details_jobs` | `details_jobs` (built) or `lakehouse`, which `params/capabilities.yaml` rejects until built: "not built yet, needs Lakehouse data extraction enabled in the org" |
| `insights.schedule` | `rate(1 hour)` | EventBridge Scheduler expression |
| `insights.lookback_hours` | `3` | Window each scheduled `details_jobs` run fetches (overlap with the last run). Recent windows come from the details query (Section 3). |
| `insights.curated_retention_days` | `30` | S3 lifecycle on `curated/` |
| `insights.results_retention_days` | `7` | S3 lifecycle on `results/` |

Plus `deployment.name`, `aws.region`, `aws.account_id`, `genesys.region`. The module needs no scenario inputs: the queries use Genesys fields and module 01's attribute names, which are module contracts rather than story.

## 2. The curated row (`schemas/curated_conversation.schema.json`)

One object per conversation. Every field is optional except the ID and start time, because an open conversation has no end yet.

| Field | From (details jobs) |
|---|---|
| `conversation_id` | `conversationId` |
| `conversation_start`, `conversation_end` | `conversationStart`, `conversationEnd` (ISO 8601) |
| `channel` | the customer participant's first session `mediaType` |
| `intent`, `verified`, `journey_step`, `reason_code` | customer participant attributes `careconnect.intent`, `careconnect.verified` (bool), `careconnect.journey_step`, `careconnect.reason_code` |
| `handoff_category`, `handoff_route` | `careconnect.handoff_category`, `careconnect.handoff_route` |
| `reached_queue`, `reached_agent` | any participant with purpose `acd`, or `agent` |
| `contained` | `not reached_queue and not reached_agent` |
| `bot_interactions`, `flow_seconds`, `queue_seconds` | sums of `nBotInteractions`, `tFlow`, `tAcd` over all sessions (ms → s) |
| `flows` | array of `{name, type, exit_reason, transfer_type}` from each session's `flow` object |
| `source`, `ingested_at` | `details_jobs`, and the run time |

The details query returns the same shape as details jobs, but without participant attributes. For conversations from the query, the source reads the six `careconnect.*` keys above from the conversations API and puts them on the customer participant before `curate()` runs (Section 3). The query results seen in the sandbox also had no `nBotInteractions` metric, so `bot_interactions` is 0 for those rows; so no query relies on it; the containment query uses `journey_step = '2'`.

Never stored: message or transcript text, `careconnect.handoff_summary` (free text the AVA writes), `careconnect.patient_ref`, participant names, addresses, phone numbers (ANI/DNIS), email addresses, and any other attribute. The mapper has an explicit allowlist of attribute keys, and the schema has `additionalProperties: false`. Rows are validated before writing, and anything undeclared is dropped (`filter_to_schema`).

Key: `curated/dt=<start date, UTC>/<conversation_id>.json`. A rerun overwrites the same key, so ingest is idempotent without a database, and later runs fill in an open conversation's end.

## 3. Ingest function (`src/ingest/`)

- `sources.py`: `DetailsJobsSource(client).conversations(start, end)` yields raw conversation dicts.
  - It first reads `GET /api/v2/analytics/conversations/details/jobs/availability`. Details jobs only see conversations up to `dataAvailabilityDate` (A), which can be hours or a day or two behind. A missing or unreadable date raises.
  - **Older than A** (backfills): it POSTs a details job for `start … min(end, A)`, then polls the job status every 3 s until `FULFILLED`. `FAILED`, `CANCELLED` or `EXPIRED` raises, and a timeout after 4 minutes raises too. It then reads `results?pageSize=1000&cursor=...` until there's no cursor.
  - **Newer than A** (the usual case for the hourly run): it POSTs `/api/v2/analytics/conversations/details/query` for `max(start, A) … end`, in spans of at most 7 days (the query's limit without filters), pages of 100, until `totalHits`. For each conversation it calls the vendored helper `get_participant_attributes(conversation_id, ATTRIBUTES)`, which reads `GET /api/v2/conversations/{id}` and keeps only the requested keys, and puts the result on the customer participant.
  - A conversation that falls in both parts is written twice; the query's write comes second and wins (newer data). It records how many conversations came from each API (`from_jobs`, `from_query`), and the handler logs them.
  - `LakehouseSource` isn't built in v1. The Terraform precondition and `capabilities.yaml` refuse the value; the class name is reserved.
- `mapping.py`: `curate(raw, ingested_at) -> dict`. It's pure, which keeps it unit-testable from synthetic API responses.
- `handler.py`:
  1. window = `now - lookback_hours` … `now`;
  2. for each conversation: curate, validate, then `put_object` (SSE-KMS with the module key);
  3. log `insights_ingest` with the counts written, skipped as invalid, and failed, plus the window and duration.

  A direct invocation with `{"start": ..., "end": ...}` runs a given window. The step 8 test and backfills use this.
- Uses the vendored helpers `config`, `logs`, `contracts` and `genesys`, the same as module 05's Genesys calls.
- Lambda: Python 3.12, arm64, 256 MB, 5-minute timeout. The scheduler invokes it asynchronously with 2 retries and no dead-letter queue (demo).

## 4. Query layer

- **Glue database** `careconnect_<d>_11` (hyphens become underscores). **Table** `conversations`:
  - storage: external, location `s3://<bucket>/curated/`;
  - SerDe: `org.openx.data.jsonserde.JsonSerDe`;
  - columns: those of the curated row, with `flows` as `array<struct<name:string,type:string,exit_reason:string,transfer_type:string>>`;
  - partition key `dt` (string), with projection enabled: date type, `yyyy-MM-dd`, range `NOW-90DAYS,NOW`, `storage.location.template` set. No crawler and no `MSCK REPAIR`.
- **Workgroup** `careconnect-<d>-11`:
  - enforces its result configuration: `s3://<bucket>/results/`, SSE-KMS with the module key;
  - bytes-scanned cutoff of 1 GB per query (demo guard);
  - `force_destroy` so teardown removes query history.
- **Named queries** (`queries/*.sql`, loaded by Terraform with `templatefile` for the database and table names):
  - `ava_containment`: by day and intent, verified conversations module 01 handed to the AVA (`journey_step = '2'`, set by module 01 before it calls the AVA; revised after review). Shows contained, handed off, and the containment rate.
  - `escalation_reasons`: by day, the conversations that reached a queue, grouped by `handoff_category` (or `reason_code` when there's no AVA handoff) and `handoff_route`.
  - `flow_outcomes`: `CROSS JOIN UNNEST(flows)`, grouped by flow name, type, exit reason and transfer type, with counts.

## 5. Infra (`infra/`)

- **S3 bucket** (`bucket_prefix = careconnect-<d>-11-lake-`):
  - KMS; public access block; TLS-only bucket policy;
  - lifecycle: `curated/` expires after `curated_retention_days`, `results/` after `results_retention_days`;
  - versioning off (demo: data is re-ingestable); `force_destroy`.
- **KMS key** (S3, Lambda environment, logs), as in the other modules.
- **Ingest Lambda, role, log group** (KMS, 7 days, data protection policy from module 12 or the module's copy). The role can:
  - read module 12's Genesys secret, and decrypt it through Secrets Manager with module 12's key;
  - `s3:PutObject` on `curated/*` only, with `kms:GenerateDataKey` through S3;
  - write its own logs and X-Ray traces.
- **EventBridge Scheduler** schedule `careconnect-<d>-11-ingest`, flexible window off, with its own role allowed `lambda:InvokeFunction` on the ingest function only.
- **Glue database and table, Athena workgroup, named queries.**
- **SSM outputs:** `lake_bucket`, `glue_database`, `glue_table`, `athena_workgroup`, `ingest_function_name`, and `named_query_ids` (JSON).
- **Preconditions:** module 12 deployed (Genesys secret and keys); `insights_source == "details_jobs"`.

Depends on module 12 only. Module 01's attributes appear when module 01 is deployed. Without it, the queries still count conversations, but intent and handoff columns are empty.

## 6. README: the tuning loop (Requirement 4)

A "Turn findings into AVA changes" section, laid out as a table: what you see → what it may mean → what to change (scenario pack) → who approves. For example:

- Low containment for an intent → the AVA's instructions or tool wording for that task (`steps/2-self-service.yaml#ava`), or more front-door samples (`steps/1-front-door.yaml#intents`).
- Many `out_of_scope` handoffs → the requests the AVA can't serve: a new tool or intent, or accept and route better.
- Flow exits with `error` → the flow and the data action behind it.

Every change goes through a pull request a person reviews, then a redeploy of the module that reads the field (01 or 03). The relevant E7 or step tests run again before merging. Nothing is changed automatically.

## 7. Evals

- **Unit tests (no AWS):**
  - `curate()` on synthetic details responses: a contained web chat, a handoff with a red flag, a voice call with an IVR flow, an open conversation;
  - forbidden fields never appear (summary, patient reference, names, ANI, message text);
  - schema validation; keys and partitions; the window, overlap and direct-window event;
  - job polling (fulfilled, failed, timeout) and cursor paging with a fake client;
  - the split at the availability date (jobs only, query only, both), query paging and 7-day spans, attributes added to the customer participant with only the allowlisted keys requested, and a missing availability date;
  - the handler with a fake S3;
  - queries: rendered SQL references only curated columns, the right database and table, and no `SELECT *`;
  - the Glue column list matches the curated schema.
- **E5 step 8 (`scripts/release/e5_step8.py`, sandbox):**
  1. Runs E7 cases `e7-01` (contained refill), a red-flag case and an out-of-scope case through `messaging_evals.py --only`.
  2. Invokes ingest for the test window. The details query serves it, so the chats are visible within a minute or two. It retries for up to 10 minutes.
  3. Runs the three named queries and a check query restricted to conversations started in the test window.

  Pass: at least one contained `prescription_refill`, at least one `red_flag` handoff, at least one `out_of_scope` handoff, every query runs, and the curated rows contain only schema fields. It prints counts only.
- **E14:** the log scan after the test (the ingest function's log holds counts only). **E15:** teardown scan. **E2, E6, E13:** as usual.

## 8. Switching to Lakehouse later (what it will take)

1. Look at a real extract file's columns for the conversations schema.
2. Write `LakehouseSource`: list the metadata since the last run (state: the newest `dateCreated` seen, kept in an SSM parameter), download each file through its signed URL, read the Parquet with `pyarrow`, and map rows to curated rows. That means module 04's build-step pattern for the dependency. Write tests with a small Parquet fixture shaped like the real one.
3. Allow `lakehouse` in `capabilities.yaml` and the precondition. Grant the client `analytics:datawarehouse:view`. Redeploy and rerun E5 step 8.

The curated schema, Glue table, queries, README checklist and step 8 test stay the same.

## 9. Risks

- **Analytics delay.** Details jobs lag by hours to a day or two (`dataAvailabilityDate`); the details query doesn't. The source splits at that date (Section 3). An open conversation changes after it's written; the 3-hour overlap rewrites recent rows on every run. A conversation that stays open longer than the overlap keeps the values from its last run until a backfill covers it.
- **One conversations API call per recent conversation.** The details query has no participant attributes, so each recent conversation costs one `GET /api/v2/conversations/{id}`. The query counts every conversation active in the window, including long-open messaging conversations (28 for a 2.5-hour window in the sandbox). The Genesys client retries 429s with `Retry-After`. At demo volume this stays well inside the rate limit and the 5-minute timeout; at production volume, use Lakehouse or the participant attributes search.
- **JSON SerDe and nested arrays.** `array<struct>` with the OpenX SerDe is well supported. If Athena trips on a field name, the mapper uses snake_case everywhere.
- **Job limits.** The details jobs API has per-org limits on concurrent jobs. One job per hour stays well within them, and a 429 or job failure raises, so the scheduler's retry runs it again.
- **Containment definition.** "No queue or agent" counts a patient who simply left as contained. The README says so, and the flow outcomes query shows user exits.

## 10. Sandbox findings (17 November 2026) and the revision

The first sandbox run (tasks 4.1 to 4.3) found:

1. **Details jobs data lags.** The manual 48-hour ingest wrote 380 rows and all three queries ran. But the step 8 chats never appeared: `GET .../details/jobs/availability` returned `dataAvailabilityDate` about 12 hours behind the current time, and the newest curated row was from the evening before. Genesys documents jobs as the API for historical data, available after Genesys loads it into its own data lake (hours to a day or two), and the details query as the API for recent data. With jobs only, the hourly run's 3-hour window would almost never contain anything.
2. **The details query has no participant attributes.** A probe of the query for the test window returned the three chats with every participant's `attributes` empty. `GET /api/v2/conversations/{id}` returned the customer's `careconnect.*` attributes, with participant IDs that match the analytics participants.
3. **Module 01 sent contained AVA conversations to a queue.** All three test chats, including the contained refill (`e7-01`, which E7 scored as contained), had an `acd` participant: the inbound message flow transferred after the AVA returned. The cause: the flow's "Handed off?" check compared `Flow.handoff_route != ""`, but Get Participant Data leaves the variable NOT_SET when the AVA wrote no route, so the check was true for every conversation. It now uses `!IsNotSetOrEmpty(Flow.handoff_route)` (`modules/01-front-door/flows/inbound-message-flow.yaml.tftpl`). E7 didn't catch this because it scores the AVA's replies, not the routing after the AVA. Step 8 did, which is what it's for.

Revision (option 1 chosen): the `details_jobs` source reads the availability date and splits the window, jobs for the older part and the details query plus the conversations API for the newer part (Section 3). Nothing else changes: same parameter value, curated schema, Glue table, queries and step 8 expectations. E14 passed on the first run (no patient data in the last 60 minutes of logs).

Second run, after redeploying 11 and 01 on the same sandbox:
- E5 step 8 **passed** on the first ingest attempt, about a minute after the chats: 31 rows written, 3 conversations in the test window, 3/3 expectations met (`s8-contained-refill`, `s8-red-flag-handoff`, `s8-out-of-scope-handoff`). The queries returned 7, 11 and 15 rows, and 31 curated rows held only schema fields. The contained refill passing confirms the module 01 fix; the two handoffs still reached their queues.
- E14 passed (last 60 minutes).

## 11. Changes after the Slice 5 code review (17 November 2026)

- **Containment query (review #3).** The query required `journey_step = 'self_service' OR bot_interactions > 0`. Module 01 writes `journey_step` as `"1"`, and the details query returns no bot-interaction metric, so on the hourly path the query counted nothing. Step 8 passed anyway because of #2 below. Module 01 now sets `careconnect.journey_step` to `"2"` when it hands a verified patient to the AVA, and the query filters on `journey_step = '2'`. The `left_without_bot_interaction` column is gone (it relied on the missing metric); the flow outcomes query shows user exits. The test fixtures use module 01's real values.
- **Step 8 checks the shipped queries (#2).** The chat harness records each case's conversation ID (`messaging_evals.py --report-conversations`). Step 8 fails at once if the chat harness exits non-zero, checks each expectation against its own case's curated row, and runs each named query as deployed but restricted to the test conversations (`conversation_id IN (...)` added to its `WHERE`), checking the grouped counts listed under `queries:` in `e5-step8.yaml`. Other traffic in the window no longer counts.
- **Partition projection follows retention (#7).** `projection.dt.range` is `NOW-<curated_retention_days + 1>DAYS,NOW`, so every kept row is queryable.
