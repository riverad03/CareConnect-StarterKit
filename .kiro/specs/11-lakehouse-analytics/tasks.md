# Tasks: 11-lakehouse-analytics (Slice 5)

Design approved 17 November 2026. Tasks are grouped in waves. Tasks in the same wave touch different files and can be built at the same time. A wave starts when the one before it is done. Each task lists the files it owns, so parallel builders don't collide.

Shared contract every wave-1 task builds against: the curated row in `design.md` Section 2 (field names and types). Module folder: `modules/11-lakehouse-analytics/`.

## Wave 1: independent pieces (all in parallel)

- [x] 1.1 **Contract and ingest code.**
  - Files: `schemas/curated_conversation.schema.json` and its examples (one valid, plus negatives with `handoff_summary` and `patient_ref`).
  - Code in `src/ingest/`: `mapping.py` (`curate()` with an explicit attribute allowlist); `sources.py` (`DetailsJobsSource`: create the job, poll it, page by cursor; `LakehouseSource` reserved and not built); `__init__.py`.
  - Tests: `tests/test_mapping.py`, `tests/test_sources.py`, `tests/conftest.py` (synthetic details responses), `tests/requirements.txt`, `pytest.ini`.
- [x] 1.2 **Queries.**
  - Files: `queries/ava_containment.sql`, `queries/escalation_reasons.sql`, `queries/flow_outcomes.sql` (templates with `${database}` and `${table}`).
  - Tests: `tests/test_queries.py`. It checks that the queries use only curated columns, contain no `SELECT *`, and that the template variables render.
- [x] 1.3 **Infra.**
  - Files: `infra/` (versions, variables, main with preconditions, kms, s3, glue and athena, lambda, iam, scheduler, data protection, ssm, outputs, `terraform.tfvars.example`), and `module.yaml`.
  - Builds against the Section 2 columns and the file paths in 1.1 and 1.2.
- [x] 1.4 **Parameters.**
  - Files: `params/schema.json` (`insights` block), `params/capabilities.yaml` (`insights.source` built: `details_jobs`), `params/example.yaml`, `params/demo.yaml`.
  - Tests: `scripts/tests/test_params.py`, adding the cases that `lakehouse` is rejected and `details_jobs` is accepted.
- [x] 1.5 **Docs.**
  - Files: `README.md`, the 12 template sections plus "Turn findings into AVA changes", and `architecture.mmd`.
- [x] 1.6 **Step 8 eval.**
  - Files: `journey/careconnect-health/evals/e5-step8.yaml` (E7 case IDs and expectations), `scripts/release/e5_step8.py`.
  - Tests: `scripts/tests/test_e5_step8.py` (scoring with fakes).

## Wave 2: put it together (after wave 1)

- [x] 2.1 **Handler.**
  - Files: `src/ingest/handler.py` (window logic, direct window event, validate and write, counts-only logs).
  - Tests: `tests/test_handler.py` with a fake S3 and a fake source.
- [x] 2.2 **Vendor and validate.**
  - Run `uv run scripts/sync_helpers.py` (writes `lib/`), `terraform init`, `fmt` and `validate`.
  - Check that the Glue column list in `infra/` matches the curated schema, and add a test for it.

## Wave 3: repo-wide (after wave 2)

- [x] 3.1 `uv run scripts/check_all.py` passes, including copy-out for module 11.
- [x] 3.2 `modules/README.md` row; `BUSINESS_INTENT.md` (0.12: the details jobs source as a temporary path until Lakehouse is enabled; Section 6.2 Lakehouse row: GA, but not licensed in the sandbox org).
- [x] 3.3 Maintainers approve the commit.

## Wave 4: sandbox (after the commit)

- [x] 4.1 Deploy 12, then the secret, then 08 (load), 03 and 01 (the step 8 chats need them), then 11. Modules 03 and 01 deploy in their usual order. Module 11 only needs module 12, so it can deploy alongside 08.
- [x] 4.2 Run ingest once by hand, then the named queries (each must run). 48 hours: 380 rows written, 0 skipped, 0 invalid; the queries returned 6, 7 and 14 rows; 20 curated objects had no extra fields.
- [x] 4.3 E5 step 8, then E14. Chats 3/3; step 8 **failed**: the chats never reached the lake (details jobs lag, `design.md` Section 10). E14 passed.
- [x] 4.4 Teardown with E15 per module: 01, then 03 and 11 in parallel, then 08, then 12. (Moved to 5.6, after the fix is verified.)

## Wave 5: fix from the sandbox run (`design.md` Section 10)

- [x] 5.1 **Source.** `src/ingest/sources.py`: read the jobs availability date; details job for the older part, details query (7-day spans, pages of 100) plus `get_participant_attributes` for the newer part; `from_jobs` and `from_query` counts. `src/ingest/handler.py` logs the counts.
  - Tests: `tests/test_sources.py` (split, paging, spans, attributes, availability errors), `tests/test_handler.py` (query path, sensitive values, counts in the log).
- [x] 5.2 **Module 01 flow.** `modules/01-front-door/flows/inbound-message-flow.yaml.tftpl`: "Handed off?" uses `!IsNotSetOrEmpty(Flow.handoff_route)`, so a contained AVA conversation ends instead of going to a queue.
- [x] 5.3 **Docs.** This spec (requirements, design Sections 3, 7, 9, 10), module 11 `README.md` and `architecture.mmd`, `BUSINESS_INTENT.md` change log.
- [x] 5.4 `uv run scripts/check_all.py` passes.
- [x] 5.5 Sandbox: redeploy 11 and 01 on the running sandbox, then E5 step 8 and E14.
- [x] 5.6 Teardown with E15 per module: 01, then 03 and 11 in parallel, then 08, then 12. Check the voice number is back on its original route.
- [x] 5.7 Maintainers approve the commit.
