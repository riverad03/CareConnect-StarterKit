# 06 · Real-time transcription & sentiment

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Let Genesys Cloud transcribe the call, stream the transcript to your AWS account as events, and enrich it there with AWS language services.**

While a nurse is on a CareConnect call, Genesys Cloud voice transcription turns each utterance into text, and the **Amazon EventBridge integration** delivers it to your account, usually within 2 seconds. A Lambda function scores the patient's sentiment with **Amazon Comprehend**, finds medications, conditions, symptoms and tests with **Amazon Comprehend Medical**, stores the transcript for the rest of the step-5 modules, and publishes the insights as events.

Patterns worth copying:

- **No audio server.** The transcription events replace an AudioHook WebSocket server: there's no Fargate, no domain and no certificate. Genesys Cloud keeps the audio; AWS gets text.
- **Text stays put.** Transcript text lives in one encrypted table with a 24-hour TTL. The events on the bus carry IDs, scores and entity *counts* only, so consumers read text from one place you control.
- **Safe on at-least-once delivery.** A duplicate utterance is spotted before any Comprehend call. Sentiment is a running sum updated atomically, so parallel invocations can't lose updates.

**Where Genesys meets AWS:** [`src/transcripts/handler.py`](src/transcripts/handler.py#L13-L14), where each utterance Genesys Cloud transcribed reaches Amazon Comprehend and Comprehend Medical.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

**Step 5, real-time listen and assist.** A patient calls CareConnect's number. Module 01's voice front door asks what the caller needs, verifies them by keypad and routes the call by intent; symptom reports and red flags go to the **CareConnect Nurse Line**, whose queue has transcription on. Module 06 listens. Module 07 (assist and summary) and module 09 (the nurse's Client App) consume its `UtteranceAnalyzed` and `CallEnded` events and read the transcript table.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph G["Genesys Cloud org"]
    C["Call on a CareConnect queue<br/>(transcription on, recording on)"] -->|"1"| VT["Voice transcription<br/>low latency"]
    VT -->|"2"| INT["Amazon EventBridge integration<br/>topic: conversations.{id}.transcription"]
    API["Platform API<br/>participant data"]
  end
  subgraph A["Your AWS account"]
    INT -->|"3"| PB["Partner event bus"]
    PB -->|"4. final utterances + session status"| R["Rule"]
    R -->|"5"| F["Lambda analyzer"]
    F -->|"6. first utterance only"| API
    F -->|"7"| CP["Comprehend<br/>sentiment (patient)"]
    F -->|"7"| CM["Comprehend Medical<br/>entities (both speakers)"]
    F -->|"8"| T[("DynamoDB transcripts<br/>text + insights, 24 h, KMS key")]
    F -->|"9. IDs + scores only"| IB["Insights bus<br/>UtteranceAnalyzed, CallEnded"]
    R -.->|"failures"| Q[("SQS DLQ")]
  end
  IB -.-> M07["Modules 07 and 09"]
  T -.-> M07
```

1. The call is on a CareConnect queue with transcription on. The org records the call, which Genesys Cloud voice transcription needs.
2. Genesys Cloud publishes each utterance, and the start and end of the transcription session, on the topic `v2.conversations.{id}.transcription`.
3. **This is where Genesys Cloud and AWS meet.** The integration delivers the events to the partner event bus `aws.partner/genesys.com/cloud/<org id>/careconnect-<deployment>-06-transcripts`.
4. The rule passes only final utterances and session status, and hands the function the event body.
5. EventBridge invokes the analyzer.
6. On a conversation's first event, the analyzer reads `careconnect.journey_step` from its participant data (set by module 01) and caches the answer. It drops every other conversation with no AWS AI calls.
7. It calls Comprehend (`DetectSentiment`, patient utterances only) and Comprehend Medical (`DetectEntitiesV2`, both speakers) in parallel. It keeps medications, medical conditions (with symptom, sign and diagnosis traits) and tests or treatments above 0.6 confidence. It drops protected health information entities.
8. It stores the utterance, its insights and the call's running sentiment in the transcript table (customer-managed key, deleted after 24 hours). A duplicate delivery stops here.
9. It publishes `UtteranceAnalyzed` per utterance and `CallEnded` once, on the module's insights bus. The last utterances can arrive just after `CallEnded`, so its counts and sentiment are a snapshot. For the whole call, read the transcript table a few seconds after `CallEnded`.

Failures: EventBridge retries for up to 5 minutes, then the event goes to the encrypted dead-letter queue, which keeps it for one day. A live insight is of no use after that.

Contracts: [`schemas/`](schemas/) for the transcription event body, `UtteranceAnalyzed` and `CallEnded`, with examples.

## Prerequisites

**Genesys Cloud org**
- **Voice transcription** set to "Enabled based on queue configuration or flow action", with **Low Latency Transcription** on: **Admin > Quality > Speech and Text Analytics > Settings**. This is an org-wide setting, so the module checks it at deploy time and stops with instructions if it's off. It never changes it.
- **Call recording on the trunk.** Genesys Cloud only transcribes recorded calls. With the default Genesys Cloud Voice trunk: **Admin > Telephony > Trunks > External Trunks**, then your trunk's Media settings.
- **Transcription on the queue.** In the CareConnect repo, set `frontdoor.enable_transcription: true` (module 01).
- **Licensing** that includes voice transcription (Genesys Cloud CX 3, or CX 1 or 2 with the speech and text analytics or WEM add-on).
- The Amazon EventBridge integration, and an OAuth client that can manage integrations, view the transcription settings and view conversations.

**AWS account:** a Region with Amazon Comprehend Medical, and permission to create EventBridge buses and rules, Lambda functions, DynamoDB tables, SQS queues, KMS keys, IAM roles, CloudWatch log groups and SSM parameters.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2 (the deploy waits for the partner event source), Python 3 (for the read-only org check), uv.

**Other modules:** [12-governance](../12-governance/) for the Genesys OAuth secret, or set `genesys_secret_arn` and `genesys_secret_kms_key_arn`. To get calls to a nurse, use [01-front-door](../01-front-door/)'s voice entry, or any call flow that sets `careconnect.journey_step` participant data and routes to a queue with transcription on.

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown. In the CareConnect repo the order is 12 → set the secret → 08 → load → 01 (with `enable_transcription` and the voice entry) → 06.

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 06-transcription-sentiment
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/06-transcription-sentiment/infra init
terraform -chdir=modules/06-transcription-sentiment/infra apply
```

Apply takes about a minute, most of it waiting for Genesys Cloud to create the partner event source.

**From a copy of this folder:** copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars` and fill in your org and Region. Export the `GENESYSCLOUD_*` variables, then run `terraform -chdir=infra init && terraform -chdir=infra apply`.

## Try it

1. Go On Queue as your demo agent, a member of **CareConnect Nurse Line (<deployment>)**.
2. Call module 01's number (`terraform -chdir=modules/01-front-door/infra output -raw voice_number`). When the bot asks how it can help, describe a symptom (for example "I'm not feeling well"), then key in a synthetic patient's date of birth (MMDDYYYY) and ZIP code. A refill request would go to Patient Services instead. Answer the call in the browser when it rings on the Nurse Line.
3. As the patient, say something like "I ran out of my water pill and my ankles are swollen". As the nurse, reply. Use made-up details only.
4. Hang up.
5. Check the analyzer's log group. Expected: `utterance` records for both channels, with sentiment labels and entity counts, then one `call` record. No text appears.
6. Check the transcript table (`terraform -chdir=infra output -raw transcript_table_name`). Expected: one `UTT#…` item per utterance, with a `MEDICATION` and a `MEDICAL_CONDITION` entity for the patient's line, and the call's `META` item with an end time.

Automated version: `tests/sandbox/test_step5_transcripts.py` (see its docstring). It waits for your call, then checks both channels, a medication entity, the patient's sentiment, `CallEnded` and latency.

## Try it on its own

**Try set:** the foundation (12 and 08) plus module 06. Module 06 reads only module 12 (the Genesys Cloud secret and its key).

You can try it in either mode, set by `transcription.genesys_events` in your parameters file (Terraform variable `transcription_genesys_events`):

- **`true` (default, the journey):** the module creates the Genesys Cloud EventBridge integration, the partner event bus, its rule and the org transcription check. A live call on a queue with transcription on is the lesson (see "Try it"); the driver below works too.
- **`false` (AWS-only mode):** none of those are created. The transcript table, the insights bus and the analyzer stay, so you can see the AWS half without call recording, transcription licensing or the org setting. Module 07 uses this mode for its own try set.

Terraform still configures the Genesys Cloud provider in AWS-only mode: the provider is declared in `infra/versions.tf` and logs in when Terraform starts, even with no Genesys resources to manage. Keep the `GENESYSCLOUD_*` variables set (`source scripts/genesys_env.sh ...`), as for module 12. The analyzer also still reads module 12's secret at start-up.

Deploy the try set (it skips modules already deployed and asks before each apply):

```bash
uv run scripts/try.py 06-transcription-sentiment --params params/<deployment>.yaml
```

Send sample input, from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m transcripts.try_it --deployment <deployment> --region <aws-region>
```

The driver makes a new conversation ID and marks that ID, and only that ID, as a CareConnect conversation in the transcript table (the `CONV#<id>` item the analyzer caches), so the analyzer makes no Genesys Cloud call for it. Every other conversation still gets the participant-data check; there is no switch that skips it. Then it invokes the analyzer with the events the rule delivers: two synthetic utterances (one patient, one nurse, written for the driver) built from `schemas/examples/transcription_event.utterance.json`, and the session end from `.ended.json`, each validated against `transcription_event` first. Expected output: the conversation ID, `analyzer: utterance try-0001 -> analyzed`, `... try-0002 -> analyzed`, `analyzer: session end -> ended`, then `transcript table: 2 UTT# items, call sentiment <LABEL>, ended: yes`. It prints IDs, outcomes and counts only, never the sample text or the entities. Open the table in the DynamoDB console to see the stored utterances and entities. Your AWS identity needs `ssm:GetParametersByPath`, `lambda:InvokeFunction` on the analyzer, and `dynamodb:PutItem`, `Query` and `GetItem` on the transcript table (with `kms:Decrypt` and `kms:GenerateDataKey` on its key).

The sample items expire with the table's TTL (`retention_hours`, 24 by default) or go with `terraform destroy`.

**Billable while deployed:** the KMS key (about $1 a month, see Cost). A driver run costs about $0.01 to $0.05, mostly Comprehend Medical.

**Participant data it reads:** `careconnect.journey_step` (module 01), once per live conversation. The driver's conversation is pre-marked instead.

## Adapt it to your use case

- **Other languages:** Comprehend Medical analyzes English only. For other languages, keep the sentiment (Comprehend supports more languages), drop or replace the entity step in `src/transcripts/analysis.py`, and set `LanguageCode`.
- **Different entities:** change `KEPT_CATEGORIES`, `KEPT_TRAITS` and `min_entity_confidence`. Comprehend Medical's ontology APIs (RxNorm, ICD-10-CM, SNOMED CT) can add codes, at extra cost.
- **Keep transcripts longer or shorter:** `retention_hours`. Both the transcripts and the conversation cache follow it.
- **Consume the insights:** add a rule on the `careconnect-<deployment>-06-insights` bus matching `source: careconnect.transcripts`. Delivery is at least once: dedupe on `conversation_id` + `utterance_id`. To read text, grant `dynamodb:Query` on `transcript_table_arn` and `kms:Decrypt` via DynamoDB on `transcript_kms_key_arn`.
- **Inspect failures:** `aws sqs receive-message --queue-url $(terraform -chdir=infra output -raw dlq_url)`. These messages contain transcript text: delete them after reading.

## Teardown

```bash
terraform -chdir=infra destroy
```

This removes the integration (Genesys Cloud deletes the partner event source), both buses, the rule, the function, the transcript table, the queue and the SSM parameters. The KMS key is scheduled for deletion after 7 days. Tear down module 06 before module 01. The org transcription setting and trunk recording are left as they are: they're org-wide, and the module never changed them. In AWS-only mode there is no integration, partner bus or rule to remove. Then confirm:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module 06-transcription-sentiment
```

## Cost

Idle cost is about **$1 per month** for the KMS key. Nothing runs between calls.

Per call, Comprehend Medical dominates: $0.01 per 100-character unit, with a 1-unit minimum per request (checked 29 Oct 2026). A 5-minute call with about 60–80 utterances costs roughly **$0.60–0.80**. Comprehend sentiment on the patient's utterances adds under a cent, and Lambda, DynamoDB and EventBridge fractions of a cent. New accounts get 85,000 free Comprehend Medical units in the first month. A run of the driver (`src/transcripts/try_it.py`, two short utterances) costs about $0.01 to $0.05. Genesys Cloud voice transcription and recording come under your org's licensing.

## Capability status

Everything here is generally available: Genesys Cloud voice transcription (low latency), the Amazon EventBridge integration, CX as Code, Amazon Comprehend and Amazon Comprehend Medical. No adapters. AudioHook Monitor, a premium add-on that streams audio, isn't used.

**Demo-only shortcuts:**
- The analyzer uses the same OAuth client that deploys the module. In production, give it a dedicated client with only Conversation > Communication > View.
- Entities and sentiment come from automated analysis. They're labeled that way and are never a diagnosis.
- With real patient data, sending transcripts to Comprehend and Comprehend Medical needs a BAA with AWS and your own compliance review. Comprehend Medical is a HIPAA-eligible service, but CareConnect makes no compliance claim.

## Optional connectors

None.

## Related Genesys blueprints

- [Transcription notifications](https://developer.genesys.cloud/analyticsdatamanagement/speechtextanalytics/transcription-notifications) and [low-latency transcription](https://help.mypurecloud.com/?p=221600).
- [Amazon EventBridge integration](https://developer.genesys.cloud/notificationsalerts/notifications/event-bridge).
- [Amazon Comprehend Medical: detect entities](https://docs.aws.amazon.com/comprehend-medical/latest/dev/textanalysis-entities.html) (AWS documentation).
