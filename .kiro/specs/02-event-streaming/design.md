# Design: 02-event-streaming (Slice 1)

Implements `requirements.md` in this folder.

## Overview

```mermaid
sequenceDiagram
  participant A as Agent (Genesys Cloud)
  participant G as EventBridge integration
  participant PB as Partner event bus
  participant R as Rule (filter + input transformer)
  participant F as followup Lambda
  participant T as DynamoDB (idempotency)
  participant API as Genesys Platform API
  participant CB as CareConnect bus
  A->>G: submits wrap-up (CareConnect code)
  G->>PB: v2.detail.events.conversation.{id}.acw
  PB->>R: match source, detail-type, wrapupCode in CareConnect codes
  R->>F: trimmed event (IDs, code, time only)
  F->>T: conditional put WRAPUP#conv#participant
  alt already done
    F-->>F: duplicate, no effect
  else new or unfinished
    F->>API: GET conversation (careconnect.intent, careconnect.verified)
    loop each scenario task
      F->>T: task record (creating)
      F->>API: POST workitem (external tag = task key)
      F->>T: task record (workitem ID)
    end
    F->>CB: FollowUpPlanned (only when reminders exist)
    F->>T: WRAPUP done
  end
```

Failed invocations are retried by Lambda (async invoke), then sent to an encrypted SQS dead-letter queue. EventBridge delivery failures go to the same queue.

## Layout

```
modules/02-event-streaming/
├── README.md, module.yaml, architecture.mmd, pytest.ini
├── infra/  versions.tf variables.tf main.tf genesys.tf eventbridge.tf lambda.tf dynamodb.tf
│           sqs.tf kms.tf iam.tf data-protection.tf outputs.tf ssm.tf terraform.tfvars.example
├── src/followup/  __init__.py handler.py planner.py tasks.py validation.py
├── lib/           config.py logs.py genesys.py      (vendored; generated)
├── schemas/       acw_event.schema.json followup_planned.schema.json
│                  workitem_create.schema.json examples/
└── tests/
    ├── requirements.txt
    ├── test_planner.py      # tasks, due times, unknown codes, no-task codes, reminders
    ├── test_handler.py      # idempotency, partial failure, missing participant data, logging (moto + fake Genesys)
    ├── test_rule.py         # event pattern + input transformer against recorded samples
    ├── samples/             # recorded-shape ACW events (synthetic IDs)
    └── sandbox/test_step7.py
```

## Module 01 changes (wrap-up codes)

- `steps/7-follow-up.yaml`: each wrap-up code gets a display `name` (for example `refill_requested.name: Refill requested`). Keys stay the contract.
- Module 01 `scenario_inputs` adds `wrap_up_codes: steps/7-follow-up.yaml#wrap_up_codes`. Module 01 uses only the keys and names.
- `queues.tf`: one `genesyscloud_routing_wrapupcode` per code, named "<name> (<deployment>)". Every CareConnect queue gets all codes in `wrapup_codes`, with `acw_wrapup_prompt = "MANDATORY"`, so the agent always picks one.
- `ssm.tf` publishes `wrapup_code_ids` (JSON, key → Genesys ID).
- README: wrap-up codes added to "What this demonstrates" and the participant-data contract section.

## Component 1: Genesys side

| Resource | Settings |
|---|---|
| `genesyscloud_integration` (`amazon-eventbridge-source`) | `awsAccountId`, `awsAccountRegion` from parameters; `eventSourceSuffix` `careconnect-<dep>-02`; `eventFilter` from variable `topic_filters` (default: the ACW topic only) |
| `genesyscloud_task_management_workbin` | "CareConnect follow-up (<dep>)" |
| `genesyscloud_task_management_worktype` | "CareConnect care-plan task (<dep>)"; default workbin above; `assignment_enabled = false` (demo-only: tasks wait in the workbin; routing them to a queue is in "Adapt it") ; no custom schema |

The integration creates the partner event source `aws.partner/genesys.com/cloud/<org_id>/careconnect-<dep>-02` asynchronously. A `terraform_data` resource with `local-exec` polls `aws events describe-event-source` (up to 3 minutes) before the bus is created. The AWS CLI is already a module prerequisite.

## Component 2: EventBridge

- **Partner bus:** `aws_cloudwatch_event_bus` with `name` = `event_source_name` = the partner source name. Destroying the bus first, then the integration, removes the source (Terraform order follows the dependency).
- **Rule** on the partner bus:

```json
{
  "source": [{ "prefix": "aws.partner/genesys.com/cloud/" }],
  "detail-type": ["v2.detail.events.conversation.{id}.acw"],
  "detail": { "eventBody": { "wrapupCode": ["<CareConnect wrap-up code IDs>"] } }
}
```

- **Input transformer:** `input_paths` for `$.id` and four `eventBody` fields (Requirement 1.5). The template builds `{"event_id", "conversation_id", "participant_id", "wrapup_code_id", "event_time_ms"}`. Genesys sends `eventTime` as epoch milliseconds (checked against the topic schema in the org). Changed during build: queue, user and media type were dropped because the function doesn't use them, and EventBridge omits variables whose path is missing instead of sending null. `wrapupNotes`, `ani`, `dnis`, `addressFrom`, `addressTo` and `callbackNumbers` never reach Lambda. This is the module's main teaching point, commented in `eventbridge.tf`.
- **Target:** the Lambda, `retry_policy` (24 h max age, 185 attempts: EventBridge defaults, explicit for clarity) and `dead_letter_config` → the SQS DLQ.
- **CareConnect bus:** `careconnect-<dep>-02-followup` (custom bus) for `FollowUpPlanned`. No rule in Slice 1. Module 10 adds one.

EventBridge retries only delivery failures. Function errors are retried by Lambda's async invoke: `aws_lambda_function_event_invoke_config` with 2 retries, 1 h max age and an on-failure destination → the same DLQ. The README explains both paths and how to redrive.

## Component 3: The `followup` function

One function, Python 3.12, 256 MB, 30 s timeout, reserved concurrency 5 (the Genesys API rate limit is the real constraint).

**Configuration** (`FOLLOWUP_CONFIG`, JSON, read with the vendored `config` helper):

```json
{
  "wrapup_codes": { "<genesys id>": { "key": "nurse_follow_up",
                     "tasks": [{ "id": "nurse_callback", "title": "...", "due_in_hours": 24 }],
                     "reminders": [{ "template": "symptom_check_in", "send_after_hours": 72 }] } },
  "unknown_wrap_up_code": "ignore",
  "worktype_id": "...", "workbin_id": "...",
  "genesys_region": "us-west-2", "genesys_credentials": "<Secrets Manager ARN>",
  "followup_bus": "careconnect-demo-02-followup", "idempotency_ttl_days": 7
}
```

Terraform builds it from the scenario pack (`scenario_inputs.follow_up: steps/7-follow-up.yaml#wrap_up_codes`) joined with module 01's `wrapup_code_ids`. Templates (message text) are **not** passed: module 10 owns them.

**Processing** (`handler.py` orchestrates; `planner.py` is pure):

1. Validate the event against `acw_event.schema.json` (vendored subset validator, same approach as module 08). Invalid: log `invalid_event`, return (no retry; a malformed event won't fix itself).
2. `planner.plan(event, config)` → wrap-up key, tasks with `date_due` (event time + `due_in_hours`, UTC), reminders with `send_at`. Unknown code → `ignore` outcome.
3. Conditional put `pk = WRAPUP#<conversation_id>#<participant_id>`, `sk = WRAPUP`, `status = in_progress`. If the item exists with `status = done` → log `duplicate`, return. If `in_progress` → continue (this is a retry).
4. Read the conversation (`GET /api/v2/conversations/{id}`). Take only `careconnect.intent` and `careconnect.verified` from the customer participant's attributes; every other attribute is dropped in the helper call, before anything is stored or logged. Missing → `unknown` / false.
5. For each task, `sk = TASK#<task_id>`:
   - Item has `workitem_id` → skip.
   - Otherwise put `status = creating` (if absent). If it was already `creating` (a crash between create and record), query workitems by `externalTag` in the worktype first and reuse a match.
   - `POST /api/v2/taskmanagement/workitems` with `name` (task title), `typeId`, `workbinId`, `dateDue`, `externalTag` (`cc-` + first 32 hex of SHA-256 of `conversation:participant:task`), and `description` from a neutral template: "Follow-up for conversation <id>. Intent: <intent>. Patient verified: <yes/no>. Created by CareConnect step 7."
   - Update the item with `workitem_id`.
6. If the plan has reminders and the wrap-up item has no `published_at`: `PutEvents` `FollowUpPlanned` to the CareConnect bus, then set `published_at`. A crash between the two can publish twice; the schema documents that consumers dedupe on `conversation_id` + `participant_id`.
7. Set `status = done`. All items carry `expires_at` (TTL).

Errors from DynamoDB, Genesys (after the helper's own retries on 429 and 5xx) or EventBridge raise, so Lambda retries. Exception messages are logged as the exception class and an outcome code, never the response body.

**Logging** (vendored `logs` helper, structured JSON): `event_id`, `conversation_id`, `participant_id`, `wrapup_key`, `outcome` (`created`, `duplicate`, `ignored`, `invalid_event`, `error`), `tasks_created`, `workitem_ids`, `duration_ms`. Intent is logged (it's a routing label, not patient data); nothing else from participant data.

## Component 4: Shared Genesys helper

New `shared/python/careconnect_lib/genesys.py`, vendored into 02 (stdlib only, about 120 lines):

- `GenesysClient(region, secret_arn)`: reads `{"client_id", "client_secret"}` from Secrets Manager (module 12's format), gets a client-credentials token, caches it until 60 s before expiry (module-level, so warm invocations reuse it).
- `get(path)`, `post(path, body)` with 3 retries on 429/5xx, honoring `Retry-After`, 5 s timeout per call.
- `get_participant_attributes(conversation_id, keys)`: returns only the requested keys from the customer participant.
- Region → domain map, same as module 12's `set_secret`.
- Errors raise `GenesysError(status, operation)` without the response body.

## Component 5: DynamoDB, SQS, KMS

- Table `careconnect-<dep>-02-followup`: `pk`, `sk`, on-demand, TTL on `expires_at`, SSE with the module's CMK, PITR off (demo-only).
- SQS `careconnect-<dep>-02-dlq`: CMK-encrypted, 14-day retention. Queue policy lets `events.amazonaws.com` send from the rule ARN; the Lambda role sends for the on-failure destination.
- KMS key `alias/careconnect-<dep>-02`: rotation on; key policy allows the account root, CloudWatch Logs for `/aws/lambda/careconnect-<dep>-02-*`, and EventBridge (`kms:GenerateDataKey`, `kms:Decrypt`) for the DLQ, conditioned on the rule ARN.
- Log group `/aws/lambda/careconnect-<dep>-02-followup`: 7 days, CMK, module 12's data protection policy attached (with the same fallback copy as module 08).

## Component 6: IAM

Function role, no wildcards:

| Action | Resource |
|---|---|
| `dynamodb:GetItem`, `PutItem`, `UpdateItem` | the table |
| `events:PutEvents` | the CareConnect bus |
| `secretsmanager:GetSecretValue` | module 12's secret ARN |
| `kms:Decrypt` | module 12's key, condition `kms:ViaService = secretsmanager.<region>.amazonaws.com` |
| `kms:Decrypt`, `kms:GenerateDataKey` | module 02's key (DynamoDB, SQS) |
| `sqs:SendMessage` | the DLQ |
| `logs:CreateLogStream`, `PutLogEvents` | the log group |

Genesys side (documented, not enforced by this module): the OAuth client needs Conversation > Communication > View and Task Management > Workitem > Add/View. In the demo the deploy client from module 12 is reused (demo-only shortcut, called out in the README with the minimal role).

## Interfaces

| Name | Direction | Schema |
|---|---|---|
| Trimmed ACW event | rule → function | `acw_event.schema.json` |
| Workitem create body | function → Genesys | `workitem_create.schema.json` |
| `FollowUpPlanned` (source `careconnect.followup`) | function → CareConnect bus | `followup_planned.schema.json`: `schema_version`, `conversation_id`, `participant_id`, `wrapup_key`, `planned_at`, `task_workitem_ids[]`, `reminders[]` (`template_id`, `send_at`). No names, contact details or message text |

Published to SSM `/careconnect/<dep>/02-event-streaming/`: `followup_bus_name`, `followup_bus_arn`, `workbin_id`, `worktype_id`, `kms_key_arn`.

`module.yaml`:
- `depends_on`: `12-governance` (`genesys_secret_arn`, `kms_key_arn`, `data_protection_policy`); `01-front-door` (`wrapup_code_ids`, overridable with variable `wrapup_code_ids`, which is how a builder points it at their own codes).
- `genesys_features`: `oauth_client`, `eventbridge_integration`, `task_management`.
- `aws_services`: `eventbridge`, `lambda`, `dynamodb`, `sqs`, `kms`, `iam`, `ssm`, `cloudwatch_logs`.
- `helpers`: `config`, `logs`, `genesys`.
- `parameters`: `deployment.name`, `aws.region`, `aws.account_id`, `genesys.org_id`, `genesys.region`.
- `capability_status`: `ga`.

## Configuration

| Variable | Source | Default |
|---|---|---|
| `deployment_name`, `aws_region`, `aws_account_id`, `genesys_org_id`, `genesys_region` | parameters | — |
| `follow_up` | scenario pack | example in `terraform.tfvars.example` |
| `wrapup_code_ids` | module 01 SSM, or set directly | `null` (read SSM) |
| `topic_filters` | — | `["v2.detail.events.conversation.{id}.acw"]` |
| `idempotency_ttl_days` | — | `7` |
| `log_retention_days` | — | `7` |

## Testing

| Test | What it proves | Requirements | Evals |
|---|---|---|---|
| `test_planner.py` | Each scenario code gives its tasks and reminders; due/send times in UTC; no-task codes; unknown codes ignored | 2.1–2.5, 5.1, 5.4 | E5 (unit) |
| `test_handler.py` (moto + fake Genesys) | Duplicate delivery creates nothing; crash after workitem create reuses it via external tag; crash before publish publishes once on retry; missing participant data; API failure raises; logs contain no attribute values beyond intent | 3.1–3.4, 4.1–4.3, 6.3 | E5, E14 (unit) |
| `test_rule.py` | Renders the rule pattern and input transformer with `terraform console`; matches CareConnect samples and rejects others (local matcher for the subset used, cross-checked with `TestEventPattern` when AWS credentials exist); transformed output has only the allowed fields and validates against the schema | 1.4, 1.5 | E6 |
| Contract check (`check_all.py`) | Schema examples valid | 5.3 | E6 |
| `sandbox/test_step7.py` (opt-in) | Prompts the operator to chat through the module 01 test page and wrap up with a given code; polls the table for the new wrap-up; checks the workitems (names, due dates, workbin) and the `FollowUpPlanned` publish marker; re-invokes the function with the same trimmed event and checks no new workitems; cleans up the workitems it created | 2, 4.2, 8.3 | E5 step 7 |
| Release scans | `log_scan` (E14), `governance_scan`, `teardown_scan` (E15) | 6, 8.4 | E14, E15 |

`teardown_scan.py` gains a check for partner event sources named `aws.partner/genesys.com/cloud/<org>/careconnect-<dep>-*` that aren't `DELETED`, because event sources can't be tagged.

## Cost (idle)

Near zero: EventBridge charges per event (partner events at the custom-event rate), Lambda and DynamoDB on-demand per request, SQS per request, one KMS key (about $1/month), logs per GB. No Genesys charge beyond the org's license for workitems.

## Decisions

| Topic | Choice | Why |
|---|---|---|
| Field trimming | Input transformer, not code | Fields that aren't needed never reach the function; teaches minimum necessary at the integration point |
| Retries | Lambda async retries + DLQ; EventBridge DLQ for delivery | Two different failure paths; both end in one queue |
| Idempotency | DynamoDB records per wrap-up and per task, plus workitem external tag | Exactly-once effect even when the crash happens between Genesys create and the local record |
| Participant data | Read with the Platform API at wrap-up | ACW events don't carry attributes; subscribing to the attributes topic and correlating is harder to follow |
| Tasks | Workitems in a workbin, unassigned | Visible in Genesys; routing them is a one-line change shown in the README |
| Reminders | `FollowUpPlanned` event on a module-owned bus | Module 10 subscribes later without changes to 02 |

## Risks to verify during build

1. The exact filter shape for the workitems query by `externalTag` (`POST /api/v2/taskmanagement/workitems/query`). If it isn't filterable, fall back to recording the workitem ID before trusting the create (accepting a rare duplicate after a crash) and say so in the README.
2. How long the partner event source takes to appear, and that deleting the integration removes it (E15).
3. ~~Input transformer behavior for missing paths~~ Resolved: AWS documents that a variable whose path doesn't exist isn't created. The transformer now uses only fields every ACW event carries; an event missing one fails schema validation and is logged as `invalid_event`.
4. Message conversations: ACW event fires on the agent's wrap-up for web messaging (expected; confirmed in the sandbox run).
