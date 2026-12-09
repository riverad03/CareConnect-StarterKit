# Requirements: 11-lakehouse-analytics (Slice 5)

> Status: approved 17 November 2026 ("yes, lets go"). Every open question takes its recommended option.

## Introduction

Module 11 is journey step 8, the Lakehouse insight loop (`BUSINESS_INTENT.md` Section 5.2). Conversation data from Genesys Cloud lands in an S3 data lake in your AWS account on a schedule. Ready-made Athena queries show how often the AVA resolves requests on its own, why conversations go to a person, and how flows end. A documented review process turns those findings into AVA changes, and a person approves each one.

The pattern it teaches: *"Land Genesys Cloud conversation data in your own data lake on a schedule, keep only the fields the analysis needs, and query it with Athena."*

Requirements from Section 5.2, step 8:

- THE SYSTEM SHALL land new Lakehouse extract files in the S3 data lake before they expire. Files are kept for 72 hours.
- THE SYSTEM SHALL provide ready-made Athena queries for AVA containment, escalation reasons and flow outcomes.
- THE SYSTEM SHALL document how these findings feed AVA tuning, with a person approving each change.

Evals: E5 step 8 tests, and the module gate (E2, E6, E13, E14, E15). E10 doesn't apply: no text reaches a model in this module.

## What was checked (17 November 2026)

- **Lakehouse data extraction isn't available in the sandbox org.** The API is GA: `GET /api/v2/analytics/dataextraction/downloads/metadata` lists files, and `POST .../downloads/bulk` returns signed download URLs. Both need `analytics:datawarehouse:view`. That permission isn't in the org's permission catalog, because no licensed product includes it, so it can't be granted to any role. Granting it to the client's Developer role was accepted and silently dropped. Access has been requested from Genesys.
- **Revised after the sandbox run (17 November 2026):** details jobs only see conversations up to their `dataAvailabilityDate`, about 12 hours behind in the sandbox, so the `details_jobs` source also uses the details query (immediate, but without participant attributes) and reads the `careconnect.*` attributes from the conversations API. See `design.md` Section 10. Requirements 1.2, 1.5 and 6.1 below reflect this.
- **The analytics conversation details jobs API works now.** It's GA, and the client's existing permission (`analytics:conversationDetail:view`) is enough. A 7-day job in the sandbox returned 100+ conversations (429 messaging and 20 voice sessions). They include module 01's `careconnect.*` participant attributes (`intent`, `verified`, `handoff_category`, `handoff_route`, `journey_step`, `channel`), flow segments with `exitReason` and `transferType`, and metrics such as `nBotInteractions`, `tFlow` and `tAcd`.
- **Decision (17 November 2026):** build the details jobs source now, and switch to Lakehouse once the org has it. The source sits behind one parameter, and both sources write the same curated table, so the queries don't change when the source does.

## Glossary

- **Source:** where conversation data comes from. `details_jobs` (built now) uses the analytics conversation details jobs API. `lakehouse` (built when the org has it) uses the Lakehouse data extraction files.
- **Curated table:** CareConnect's own table of conversation facts in S3, partitioned by day, with only the fields the queries need. Both sources write it.
- **Containment:** a conversation the AVA (or the front door) resolved without a person: no queue or agent participant.
- **Escalation reason:** why a conversation went to a person: module 03's `handoff_category`, module 01's front-door reason codes, or a red flag.
- **Flow outcome:** how a flow ended, from its exit reason and transfer type.

## Requirements

### Requirement 1: Landing data on a schedule

1. THE SYSTEM SHALL run an ingest function on a schedule (EventBridge Scheduler, default hourly) that fetches conversations from the configured source.
2. WHERE the source is `details_jobs`, each run SHALL request the conversations in a window that overlaps the previous run (default: the last 3 hours), so a late or failed run loses nothing. THE part of the window older than the details jobs data availability date SHALL come from a details job, and the newer part from the details query, so conversations reach the data lake on the next run rather than hours later.
3. WHERE the source is `lakehouse`, each run SHALL list files created since the last run and copy each one before it expires (72 hours). THE parameter value `lakehouse` SHALL be refused until that path is built (precondition with a clear message).
4. Ingest SHALL be idempotent: a conversation fetched twice SHALL end up once in the curated table, with its latest values.
5. THE function SHALL use module 12's Genesys OAuth secret and SHALL need only read permissions in Genesys Cloud: analytics conversation details, and conversations (for the participant attributes the details query leaves out).

### Requirement 2: Minimum data

1. THE curated table SHALL hold only:
   - conversation ID;
   - start and end times;
   - channel (media type);
   - the front door's intent, verified flag and journey step;
   - handoff category and route;
   - whether a queue or agent was reached (containment);
   - flow names, types, exit reasons and transfer types;
   - counts and durations (bot interactions, time in flow, time in queue).
2. THE SYSTEM SHALL NOT store transcript or message text, the AVA's handoff summary (free text), participant names or addresses, phone numbers, or the patient reference. Raw API responses SHALL NOT be written to S3 on the `details_jobs` path. They're mapped in memory, and only curated rows are stored.
3. THE curated rows SHALL be validated against a schema before they're written; any other field is dropped.
4. Logs SHALL hold counts, IDs and outcomes only (E14).

### Requirement 3: Ready-made queries

1. THE SYSTEM SHALL create Athena named queries for:
   - AVA containment by day and intent;
   - escalation reasons by day, category and route;
   - flow outcomes by flow and exit reason.
2. THE queries SHALL read only the curated table, so they work unchanged on either source.
3. THE tables SHALL be defined in the Glue Data Catalog by Terraform, with partition projection (no crawlers). Athena SHALL use its own workgroup, whose results bucket is encrypted with the module's KMS key.

### Requirement 4: AVA tuning, with a person approving each change

1. THE README SHALL document a review checklist. For each query, it says what to look for and which scenario-pack field it points to, for example an AVA instruction or a tool's wording in `steps/2-self-service.yaml`, or an intent's samples in `steps/1-front-door.yaml`.
2. Changes SHALL go through a pull request that a person approves, then a redeploy of the module that reads the field. Nothing in this module SHALL change the AVA or flows automatically.

### Requirement 5: Governance, cost and teardown

1. Data lake, query results and logs SHALL be encrypted with the module's customer-managed KMS key, with public access blocked, TLS required and short default retention (demo).
2. IAM SHALL be least privilege per function: read the Genesys secret, write the curated prefix, nothing else.
3. Idle cost SHALL be low. There are no crawlers, no QuickSight subscription and no always-on compute. Athena is billed per query.
4. `terraform destroy` SHALL remove everything, including the data lake and query results (E15).

### Requirement 6: Evals

1. **E5 step 8:** run a few scripted chats through web messaging (reusing the messaging harness), run the ingest function, and check that the containment and escalation queries count those conversations with the expected outcome (contained, or handed off with the expected category).
2. **Unit tests:** the details-to-curated mapping (from synthetic API responses), the minimum-field filter, idempotent keys, the window logic, and the query SQL against a small fixture with an embedded engine, if one is available without new heavy dependencies. Otherwise, a syntax-level check.

## Open questions

1. **Schedule and window.** Proposal: run hourly over the last 3 hours (overlap for late conversations and missed runs). A conversation that's still open is written with what's known and updated on a later run. Alternative: every 15 minutes, which gives fresher data but four times as many Genesys jobs.
2. **Storage format.** Proposal: JSON Lines, one object per conversation, keyed `curated/dt=<day>/<conversation_id>.json`. Rewriting the same key makes ingest idempotent without a database, and Athena's JSON SerDe reads it. At demo volume it's fine. Alternative: Parquet, which is smaller and faster to query but needs `pyarrow` in the Lambda package (a layer or a build step, like module 04's).
3. **Which queries, exactly.** Proposal: the three in Requirement 3, plus one for step 3 delegations (prior authorization checks and benefits cases opened), if module 04's results are visible as conversation attributes. Today they aren't; the bridge doesn't write any. I'd leave that query out of v1 unless you want it.
4. **QuickSight.** Proposal: not deployed. The README explains how to point QuickSight at the Athena workgroup, because QuickSight has a per-user monthly cost. Alternative: an optional flag that creates a QuickSight data source and dataset (needs a QuickSight subscription in the account).
5. **Step 8 test data.** Proposal: the E5 step 8 test runs 3 scripted chats (one contained refill, one red-flag handoff, one out-of-scope handoff) from the existing E7 set. It then invokes the ingest function directly instead of waiting for the hourly schedule, and checks the query results. Analytics data appears within a few minutes. (Revised: true for the details query, not for details jobs; see `design.md` Section 10.)
6. **Data retention.** Proposal: curated data expires after 30 days and query results after 7 (S3 lifecycle). Both are parameters.
