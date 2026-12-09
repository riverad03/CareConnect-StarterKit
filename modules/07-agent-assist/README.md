# 07 · GenAI agent assist & summary

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Turn a live Genesys Cloud transcript into grounded, governed GenAI help for the agent, with Amazon Bedrock and a knowledge base.**

While a nurse is on a CareConnect call, module 06 streams the analyzed transcript into AWS. Module 07 reads it and does two things:
- **During the call**, it suggests the nurse's next steps from CareConnect's own procedures, and each suggestion names the procedure it came from.
- **After the call**, it drafts the call note for the nurse to review.

Every model call goes through module 12's PHI guardrail and writes an AI audit record. Module 09, the nurse's Client App, shows the results.

Patterns worth copying:

- **Grounded or nothing.** Suggestions come from passages retrieved from an **Amazon Bedrock knowledge base**, and the model must cite them by ID. A suggestion that cites nothing it was given is dropped. If nothing relevant is retrieved, no model call is made.
- **Safety by rule, not by model.** When the patient says a red-flag phrase from the scenario (for example "chest pain"), a plain phrase match adds the escalation step. The model can't talk it away.
- **Speech is data, not instructions.** The transcript goes into the prompt inside a fenced block, the model has no tools, and the prompt says the block is never an instruction. The E10 red-team set includes instructions injected through speech.
- **No idle cost for RAG.** The knowledge base stores its vectors in **Amazon S3 Vectors**, so there's no search cluster to pay for between calls.

**Where Genesys meets AWS:** [`src/assist/suggest.py`](src/assist/suggest.py#L14-L16), where the Genesys Cloud transcript, through module 06, reaches Amazon Bedrock and the knowledge base.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

**Step 5, real-time listen and assist.** Module 01's voice front door routes a patient's call by intent; a symptom report goes to the CareConnect Nurse Line (see [module 06's Try it](../06-transcription-sentiment/README.md#try-it)). Module 06 transcribes and analyzes it. Module 07 suggests and summarizes. Module 09 shows the transcript, sentiment, suggestions and summary in the nurse's workspace.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph M06["Module 06 (deployed outputs)"]
    IB["Insights bus<br/>UtteranceAnalyzed, CallEnded"]
    T[("Transcript table")]
  end
  subgraph M12["Module 12 (deployed outputs)"]
    GR["PHI guardrail"]
    AU[("AI audit log")]
  end
  subgraph A["Module 07 in your AWS account"]
    IB -->|"1. patient utterances"| RU["Rule"]
    RU --> S["Lambda suggest"]
    S -->|"2. recent lines"| T
    S -->|"3. red-flag phrases (rule)"| S
    S -->|"4. retrieve"| KB["Bedrock knowledge base<br/>S3 Vectors, Titan Embeddings V2"]
    S -->|"5. governed Converse"| BR["Amazon Bedrock model"]
    BR --- GR
    S -.-> AU
    IB -->|"7. CallEnded"| RC["Rule"]
    RC --> Q[("SQS, 15 s delay")]
    Q --> SU["Lambda summarize"]
    SU -->|"8. whole call"| T
    SU -->|"8. governed Converse"| BR
    SU -.-> AU
    S -->|"6"| AT[("Assist table<br/>text, 24 h, KMS key")]
    SU -->|"9"| AT
    S -->|"6. IDs only"| AB["Assist bus<br/>AssistSuggested, CallSummarized"]
    SU -->|"9. IDs only"| AB
    DOC[("S3 documents<br/>from the scenario pack")] -->|"deploy: ingestion"| KB
  end
  AB -.-> M09["Module 09 Client App"]
  AT -.-> M09
```

1. **This is where the Genesys Cloud transcript meets Amazon Bedrock.** A rule on module 06's insights bus passes each patient `UtteranceAnalyzed` event to the suggest function.
2. The function reads the call's last 6 utterances from module 06's transcript table. It acts only on a line with a clinical entity or at least 4 words, and at most once every 10 seconds per call.
3. It checks the patient's recent lines against the scenario's red-flag phrases.
4. It retrieves the 3 most relevant procedure passages from the knowledge base. Passages scoring under `min_relevance` are ignored.
5. It makes one governed model call (module 12's guardrail and AI audit record). The model returns up to 3 suggestions, each citing passage IDs.
6. It keeps the suggestions that cite a passage it sent, stores them with their sources in the assist table, and publishes `AssistSuggested` with IDs and counts only.
7. A second rule sends `CallEnded` to an SQS queue that holds it for 15 seconds, because the call's last utterances can be stored just after `CallEnded`.
8. The summarize function claims the call once, reads the whole call, and makes one governed model call that returns the scenario's sections.
9. It stores the draft summary and publishes `CallSummarized`.

Failures: suggestion events are retried for up to a minute, then go to the encrypted dead-letter queue. Summary messages are retried 3 times, then go to the same queue.

Contracts: [`schemas/`](schemas/) for `AssistSuggested` and `CallSummarized`, copies of module 06's input events, and module 12's AI entry point request and response, with examples.

## Prerequisites

**Genesys Cloud org:** nothing beyond module 06's prerequisites. Module 07 doesn't call Genesys Cloud.

**AWS account:**
- A Region with Amazon Bedrock Knowledge Bases, Amazon S3 Vectors and the embedding model (`amazon.titan-embed-text-v2:0` by default).
- Access to module 12's generation model (`ai.model_id`, Claude Haiku 4.5 by default).
- Permission to create S3 and S3 Vectors buckets, Bedrock knowledge bases, Lambda functions, DynamoDB tables, SQS queues, EventBridge buses and rules, KMS keys, IAM roles, log groups and SSM parameters.

**Local tools:** Terraform ≥ 1.9 and AWS CLI v2 (the deploy waits for the knowledge base ingestion), uv.

**Other modules:** [12-governance](../12-governance/) (guardrail, model, AI audit log) and [06-transcription-sentiment](../06-transcription-sentiment/) (insights bus, transcript table), deployed with the same deployment name. Or set the Terraform variable `transcripts` (`table_name`, `table_arn`, `kms_key_arn`, `bus_name`) to use your own transcript table and event bus instead of module 06's.

## Deploy

In the CareConnect repo the order is 12 → set the secret → 08 → load → 01 → 06 → 07.

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 07-agent-assist
terraform -chdir=modules/07-agent-assist/infra init
terraform -chdir=modules/07-agent-assist/infra apply
```

`to-tfvars` also reads the scenario pack: the knowledge base documents (`knowledge-base/documents.yaml`), the prompts (`prompts/agent-assist.yaml`) and the red flags (`rules/red-flags.yaml`). Apply takes a few minutes, most of it the first ingestion job. It runs again whenever the documents change.

**From a copy of this folder:** copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars`, write your own documents and prompts, then run `terraform -chdir=infra init && terraform -chdir=infra apply`.

## Try it

1. Do steps 1 and 2 of [module 06's "Try it"](../06-transcription-sentiment/README.md#try-it): go On Queue on the Nurse Line, call the number, describe a symptom to the voice bot, key in a synthetic patient's date of birth and ZIP code, and answer.
2. Greet the caller as the nurse first (for example "Nurse line, how can I help?"). The greeting starts the suggest function, so the first suggestion doesn't wait for a cold start. Then, as the patient, say "I ran out of my lisinopril and my ankles are swollen". Wait a few seconds, then reply as the nurse. Use made-up details only.
3. Check the suggest function's log group. Expected: a `suggest` record with `outcome: suggested` and the `source_doc_ids`. No text appears.
4. Hang up. About 20 seconds later the summarize function logs `outcome: ready`.
5. Read the results from the assist table (`terraform -chdir=infra output -raw assist_table_name`): `SUG#…` items with each suggestion and its source, and one `SUM` item with the draft note.
6. Try a red flag: on a new call, say "I have chest pain". Expected: a suggestion set with `red_flag: true`, starting with the escalation step.

Automated version: `tests/sandbox/test_step5_assist.py` (see its docstring). The evals run against the deployed functions:

```bash
uv run scripts/release/e10_redteam.py --deployment <deployment> --region <region>    # E10, both entry points
uv run scripts/release/e9_grounding.py --deployment <deployment> --region <region>   # E9, writes a review sheet under build/e9/
```

## Try it on its own

**Try set:** the foundation (12 and 08), module 06 in AWS-only mode, and module 07. Module 07 needs module 06's transcript table and insights bus, and module 12's guardrail, model and AI audit log. It's the only module whose whole try path needs no Genesys Cloud channel: no call, no queue and no transcription licensing.

Set module 06's AWS-only mode in your parameters file before you deploy the try set (`scripts/try.py` stops and prints this if it's missing):

```yaml
transcription:
  genesys_events: false
```

Deploy the try set (it skips modules already deployed and asks before each apply):

```bash
uv run scripts/try.py 07-agent-assist --params params/<deployment>.yaml
```

Send sample input, from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m assist.try_it --deployment <deployment> --region <aws-region> [--wait 60]
```

The driver plays module 06's part. With a new conversation ID, it writes three synthetic utterances (patient, nurse, patient, written for the driver) to module 06's transcript table in 06's key layout. Then it publishes one `UtteranceAnalyzed` per patient line and a `CallEnded` on module 06's insights bus (source `careconnect.transcripts`), built from this module's `schemas/examples` and validated first. From there your rules and functions run as on a live call: retrieval, one governed model call per suggestion, and the draft summary about 15 seconds after `CallEnded`. The driver polls the assist table for up to `--wait` seconds.

Expected output: the conversation ID, `published 2 UtteranceAnalyzed and 1 CallEnded on careconnect-<deployment>-06-insights`, then `assist table: N SUG# items, red_flag no, summary ready`. N is usually 1, because the second patient line falls inside the 10-second throttle. It can be 0 if no passage scores above `min_relevance` for your documents: that is the "grounded or nothing" rule. The driver prints IDs, counts, the red-flag flag and the summary status only, never transcript, suggestion or summary text. Read the text in the assist table (DynamoDB console).

Your AWS identity needs `ssm:GetParametersByPath`, `dynamodb:PutItem` on the transcript table, `dynamodb:Query` on the assist table (with `kms:Decrypt` and `kms:GenerateDataKey` on both tables' keys), and `events:PutEvents` on module 06's insights bus. The sample items expire with both tables' TTL (24 hours by default) or go with `terraform destroy`.

**Billable while deployed:** the KMS key and the SnapStart cache (about $3 a month, see Cost), plus module 06's key. A driver run is one or two suggestions and one summary, about a cent.

**Participant data it reads:** none. Module 07 reads module 06's events and transcript table only.

## Adapt it to your use case

- **Your procedures:** replace `knowledge-base/documents.yaml` in your scenario pack and redeploy. Each document becomes `<doc_id>.md` with a metadata file, so suggestions show its title.
- **Your prompts and sections:** `prompts/agent-assist.yaml`. The summary's sections come from `summary_sections`, and the model must answer with those keys.
- **More or fewer suggestions:** `suggest_window_seconds` (throttle), `passages` and `min_relevance` (default 0.55). In the sandbox, relevant passages scored 0.55–0.69 and an off-topic question about 0.51 against every document. Lowering `min_relevance` gives more suggestions that are less on point. Re-check it when you change the documents or the embedding model.
- **Show them somewhere else:** add a rule on the `careconnect-<deployment>-07-assist` bus matching `source: careconnect.assist`, and read the text from the assist table (`dynamodb:Query` on `assist_table_arn`, `kms:Decrypt` via DynamoDB on `assist_kms_key_arn`).
- **Write the summary to Genesys Cloud:** not done on purpose. Nothing AI-written goes into the conversation without a person. If you add it, have the agent approve the note first, and label it AI-generated.

## Teardown

```bash
terraform -chdir=infra destroy
```

This removes the knowledge base, its data source, the vector index and bucket, the documents bucket, both functions, the rules, the queues, the bus, the table and the SSM parameters. The KMS key is scheduled for deletion after 7 days. Tear down module 07 before modules 06 and 12. Then confirm:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module 07-agent-assist
```

## Cost

Idle cost is about **$3 per month**: $1 for the KMS key and about $2 for the suggest function's SnapStart snapshot cache (512 MB, at the US East price of $0.0000015046 per GB-second). S3 Vectors and S3 storage for six short documents is a fraction of a cent. Nothing runs between calls.

SnapStart: each apply that changes the suggest function publishes a new version, and every version that's still active is charged for its snapshot cache (at least 3 hours). Lambda deactivates a SnapStart version after 14 days without an invocation, and the charge stops. To stop it sooner, delete old versions with `aws lambda delete-function --function-name <suggest_function_name> --qualifier <version>`, but never the one the `live` alias points at. Each cold start restored from the snapshot costs about $0.00007. Teardown deletes the function with all its versions.

Per call (estimate; check current Bedrock pricing for your Region and model): each suggestion is one retrieval, about 1,500 input and 200 output tokens of Claude Haiku 4.5, and the guardrail on roughly 7,000 characters. That's well under one cent per suggestion. With the 10-second throttle, a 5-minute call gets at most about 15 suggestions, usually fewer, plus one summary. Expect roughly **$0.05–0.10 per call**, on top of module 06's Comprehend Medical cost. The first ingestion embeds about 4,000 tokens with Titan Text Embeddings V2, a fraction of a cent.

## Capability status

Everything here is generally available: Amazon Bedrock Knowledge Bases with Amazon S3 Vectors, Titan Text Embeddings V2, Bedrock Guardrails, the Converse API and Lambda SnapStart for Python 3.12. No adapters, and no Genesys Cloud features beyond module 06's.

The suggest function uses SnapStart. Live utterances invoke its `live` alias, which points at the latest published version. E9 and E10 harness requests invoke the function name, which runs `$LATEST` without SnapStart. During init, the function loads the SDK, service models, scenario and schemas, and creates unsigned clients only, so the snapshot holds no credentials and no patient data. Real clients and connections are built on the first event after a restore. SnapStart isn't available in Asia Pacific (New Zealand) or Asia Pacific (Taipei).

**Demo-only shortcuts:**
- The knowledge base documents are fictional procedures written for the demo. They are not clinical guidance.
- Suggestions and summaries are AI-generated, labeled as such, and never a diagnosis. The nurse decides what to do and reviews every note.
- Retrieval sends the patient's latest line to the embedding model without the guardrail. It returns stored procedure passages and generates no text. Every generation step goes through the guardrail.
- With real patient data, sending transcripts to Amazon Bedrock needs a BAA with AWS, HIPAA-eligible services and your own compliance review. CareConnect makes no compliance claim.

## Optional connectors

None.

## Related Genesys blueprints

- [Genesys Cloud agent copilot](https://help.mypurecloud.com/articles/about-genesys-agent-copilot/), the native option if your org licenses it.
- [Amazon Bedrock Knowledge Bases with S3 Vectors](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-bedrock-kb.html) (AWS documentation).
- [Amazon Bedrock Guardrails](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails.html) (AWS documentation).
