# 09 · Embedded agent app

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Embed your own app in the Genesys Cloud agent workspace, sign the agent in with Genesys Cloud, and push live AWS results to it over a WebSocket.**

During a call, a panel next to the conversation shows:
- the live transcript, with the medications and conditions found in each line;
- the patient's sentiment and its recent trend;
- suggested next steps, each with the procedure it came from;
- after hang-up, the draft call note, which the agent edits and copies into the wrap-up.

Modules 06 and 07 produce all of this in AWS. Module 09 gets it to the screen.

Patterns worth copying:

- **No service credential in the running app.** The agent signs in with Genesys Cloud (Authorization Code with PKCE, no secret in the browser). The WebSocket asks Genesys Cloud, with that agent's own token, who they are and whether they're an agent on the conversation. Only then does it send anything. The token is never stored.
- **The token isn't in the URL.** Browsers can't send an auth header on a WebSocket, and URLs end up in logs. The app connects, then sends the token in its first message.
- **Text never rides an event bus.** Modules 06 and 07's events carry IDs. The push function reads the text from their tables, only when someone is subscribed, and sends it over the authenticated WebSocket.
- **One build, any deployment.** The app reads its settings from `config.json`, which Terraform writes. CloudFront's default domain gives HTTPS, so there's no domain or certificate to buy.

**Where Genesys meets AWS:** [`src/agent_app/genesys_user.py`](src/agent_app/genesys_user.py#L1-L6), where the WebSocket function asks Genesys Cloud, with the agent's own token, who they are and whether they're on the conversation.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

**Step 5, real-time listen and assist.** Module 01 routes the patient's call to the CareConnect Nurse Line. Module 06 transcribes and analyzes it, and module 07 suggests and summarizes. Module 09 is what the nurse sees.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  subgraph G["Genesys Cloud"]
    W["Interaction Widget<br/>(queue + voice filter)"]
    L["Login (PKCE)"]
    API["Platform API"]
  end
  subgraph A["Module 09 in your AWS account"]
    CF["CloudFront"] --> S3[("S3: React app + config.json")]
    WS["API Gateway WebSocket"] --> SK["Lambda socket"]
    SK -->|"4. who, and on this call?"| API
    SK --> C[("Connections table<br/>IDs only, TTL")]
    R["Rules"] --> P["Lambda push"]
    P --> C
    P -->|"7"| WS
  end
  subgraph M["Modules 06 and 07 (deployed outputs)"]
    IB["Insights bus"] -->|"5"| R
    AB["Assist bus"] -->|"5"| R
    T[("Transcript and assist tables")]
  end
  W -->|"1. opens the app per call"| CF
  W -->|"2. sign in (popup)"| L
  W -->|"3. connect + subscribe"| WS
  SK -->|"backlog"| T
  P -->|"6. read text"| T
```

1. **This is where Genesys Cloud and AWS meet on screen.** When a voice call from the CareConnect queue reaches an agent in the module's group, Genesys Cloud opens the Interaction Widget and loads the app from CloudFront with `conversationId` in the URL.
2. The agent signs in with Genesys Cloud in a popup. The login page can't be framed. The popup returns a code, and the app exchanges it, with its PKCE verifier, for the agent's token. The token stays in memory.
3. The app opens the WebSocket and sends `{"action": "subscribe", "conversation_id", "token"}`.
4. The socket function calls `GET /api/v2/users/me` and `GET /api/v2/conversations/{id}` with the agent's token. If the agent is on the call, it records the subscription (user and conversation IDs, 2-hour expiry) and replies with the call so far. Otherwise it replies `unauthorized` or `forbidden` and closes the connection.
5. Rules on module 06's insights bus (`UtteranceAnalyzed`, `CallEnded`) and module 07's assist bus (`AssistSuggested`, `CallSummarized`) invoke the push function.
6. If anyone is subscribed to the conversation, the push function reads the line, suggestion set or summary from module 06's or module 07's table.
7. It sends the update to each subscribed connection, and forgets connections that have closed.

Contracts: [`schemas/`](schemas/) for every WebSocket message (`ws_*`), plus copies of modules 06 and 07's events, with examples. The app's tests check its recorded messages against the same schemas.

## Prerequisites

**Genesys Cloud org**
- **Client App integrations**, with the Interaction Widget type (`embedded-client-app-interaction-widget`) available.
- An OAuth client for the deploy (module 12's) that can create OAuth clients, groups and integrations.
- Agents who use the panel need permission to view conversations (default agent roles have it). Without it, the panel says the transcript isn't available.

**AWS account:** permission to create S3 buckets, CloudFront distributions, API Gateway WebSocket APIs, Lambda functions, DynamoDB tables, SQS queues, EventBridge rules, KMS keys, IAM roles, log groups and SSM parameters.

**Local tools:** Node.js 22 LTS (see `web/.nvmrc`), Terraform ≥ 1.9, uv.

**Other modules:** all optional. In the journey, [01-front-door](../01-front-door/) owns the queue the panel appears on, and [06-transcription-sentiment](../06-transcription-sentiment/) and [07-agent-assist](../07-agent-assist/) feed it, deployed with the same deployment name. Instead, you can set these Terraform variables yourself: `widget_queue_id` (instead of module 01's queue), `transcripts` and `assist` (each `table_name`, `table_arn`, `kms_key_arn`, `bus_name`, instead of module 06's and module 07's outputs). Without the module and without the variable, the module creates its own stand-in (see "Try it on its own"). [12-governance](../12-governance/) is optional too: without it, the label defaults to "AI-generated" and the module's own log data protection policy applies. The driver needs module 12's Genesys secret, or `--genesys-secret-arn`.

## Deploy

In the CareConnect repo the order is 12 → set the secret → 08 → load → 01 → 06 → 07 → 09.

```bash
(cd modules/09-agent-app/web && npm ci && npm run build)      # Node 22
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 09-agent-app
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/09-agent-app/infra init
terraform -chdir=modules/09-agent-app/infra apply
```

The plan stops with instructions if `web/dist/` is missing. The first apply takes 5 to 10 minutes, most of it creating the CloudFront distribution. Your user (`frontdoor.agent_email`) is put in the app's Genesys Cloud group. Add other agents to that group, which is the `widget_group_id` output.

**From a copy of this folder:** build the app the same way, copy `infra/terraform.tfvars.example` to `infra/terraform.tfvars` and fill it in, export the `GENESYSCLOUD_*` variables, then run `terraform -chdir=infra init && terraform -chdir=infra apply`.

## Try it

1. Go On Queue on the Nurse Line and call module 01's number. When the voice bot asks how it can help, describe a symptom (for example "I'm not feeling well"), then key in a synthetic patient's date of birth (MMDDYYYY) and ZIP code. The panel appears only on the Nurse Line, so don't open with a refill request: that goes to Patient Services. Answer the call in the workspace.
2. Open **CareConnect assist** from the interaction's side panel and choose **Sign in**. Allow the popup the first time. After the module's first apply, reload Genesys Cloud in your browser before the call: a tab opened before the widget existed may not offer the panel.
3. Once you're connected on the Nurse Line, greet the caller as the nurse first (with module 07 deployed, the greeting warms its suggest function), then say as the patient "I ran out of my lisinopril and my ankles are swollen". Use made-up details only. Expected within a few seconds:
   - your line in the transcript, with "lisinopril" and "ankles are swollen" as chips labeled automated;
   - the patient's sentiment;
   - a suggestion set whose sources open to the procedure text.
4. Reply as the nurse, then hang up. **Don't choose a wrap-up code yet:** finishing wrap-up closes the panel. The panel says the summary is being drafted, and about 20 seconds after hang-up the draft appears. Edit it, choose **Copy**, then finish wrap-up.
5. Close and reopen the panel: the call so far loads again (the backlog).

Automated checks: `tests/sandbox/test_step5_screen.py` (see its docstring) checks the subscription, the pushed messages and E12. It also confirms that a made-up token is refused.

## Try it on its own

**Try set:** the foundation (12 and 08) plus module 09. Modules 01, 06 and 07 are optional. For each one that isn't deployed (and whose override variable isn't set), module 09 creates a stand-in (`infra/standins.tf`):

- without 01: a queue **CareConnect Agent App (<deployment>)**, with the app's group as members;
- without 06: an insights bus `careconnect-<deployment>-09-insights` and a transcript table `careconnect-<deployment>-09-transcripts` in module 06's key layout;
- without 07: an assist bus `careconnect-<deployment>-09-assist` and an assist table `careconnect-<deployment>-09-assist` in module 07's key layout.

The tables use this module's KMS key and expire items after a day (`expires_at`). The module publishes what it uses as `widget_queue_id`, `feed_insights_bus_name`, `feed_assist_bus_name`, `feed_transcript_table_name` and `feed_assist_table_name`: the other modules' names when they're deployed, otherwise the stand-ins. With 01, 06 and 07 deployed, no stand-in is created. If you deploy one of them later in the same deployment, re-apply module 09: it switches to that module's queue, bus or table and removes the stand-in.

Deploy the try set (it skips modules already deployed and asks before each apply):

```bash
uv run scripts/try.py 09-agent-app --params params/<deployment>.yaml
```

Then, from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m agent_app.try_it --deployment <deployment> --region <aws-region> --genesys-region <genesys-region> [--wait 300]
```

The live interaction is the lesson. The driver creates a callback on the app's queue (`POST /api/v2/conversations/callbacks`), with a made-up number in the 555-01xx range kept for fiction, and waits up to `--wait` seconds (default 300) for an agent to connect. Go on queue for that queue as a member of the app's group, answer the interaction, and open **CareConnect assist** next to it. Once you're connected, the driver writes sample items for that conversation into the feed tables (three utterances, one suggestion set and one summary, all synthetic text written for the driver) and publishes `UtteranceAnalyzed`, `AssistSuggested`, `CallEnded` and `CallSummarized` on the feed buses, built from `schemas/examples` and validated. The push function delivers them to the panel as it would from modules 06 and 07. The suggestion and the summary carry module 12's AI label.

Expected output: the conversation ID, `an agent is connected`, `backlog: 3 utterances, 1 suggestion set, 1 summary written` and `events published: UtteranceAnalyzed 3, AssistSuggested 1, CallEnded 1, CallSummarized 1`. The panel shows the sample transcript, the suggestion and the draft summary. Close and reopen the panel to see the backlog load. End and wrap up the interaction yourself: the driver never disconnects a conversation an agent answered. If nobody answers in time, it disconnects the conversation it created. The driver prints IDs, outcomes and counts only.

The Interaction Widget shows on voice calls (`communicationTypeFilter`, see "Adapt it to your use case"). On the stand-in queue it also shows on callbacks (`call,callback`), so the panel can open next to the driver's callback. With module 01 deployed, the app's queue is 01's queue and the filter stays `call`: the panel doesn't open on the driver's callback there, and the voice call in "Try it" is the way to see it. The panel on the driver's callback hasn't been checked live yet. If it doesn't appear, the feed still lands: the backlog is in the tables for a day.

**With modules 06 and 07 deployed** (a journey deployment), the feed buses and tables are theirs, so the driver's events reach them too. `CallEnded` on module 06's insights bus is what module 07's summary rule listens for. Module 07 then likely drafts a summary of the driver's three synthetic utterances: one governed Amazon Bedrock call (through module 12's guardrail), under a cent (see module 07's Cost). Its draft replaces the driver's summary item, so the panel may show 07's AI-labeled draft rather than the driver's sample text.

Your AWS identity needs `ssm:GetParametersByPath`, `secretsmanager:GetSecretValue` on module 12's Genesys secret, `dynamodb:PutItem` on the feed tables (with `kms:Encrypt` and `kms:GenerateDataKey` on their keys) and `events:PutEvents` on the feed buses. Module 12's OAuth client needs to create and disconnect callbacks on the queue and view conversations.

**Left behind:** the sample items expire after a day, and `destroy` removes the stand-in tables and buses with them. With modules 06 and 07 deployed, the sample items land in their tables and expire the same way.

**Billable while deployed:** the KMS key (see Cost). The stand-in tables and buses bill per use. A driver run on the stand-ins is a few requests, fractions of a cent. With module 07 deployed, add module 07's summary model call.

**Participant data it reads:** none.

## Adapt it to your use case

- **Wording:** `steps/5-listen-assist.yaml` in your scenario pack (titles, speaker names, labels). Section labels for the summary come from module 07's `summary_sections`.
- **Which calls:** `widget_queue` (a module 01 queue key), or edit `queueIdFilterList` and `communicationTypeFilter` in `infra/genesys.tf` (for example `call,chat`; the stand-in queue uses `call,callback`).
- **Who sees it:** members of the app's group. Add agents in Genesys Cloud.
- **More on screen:** add a message type in `src/agent_app/push.py` and `schemas/`, then handle it in `web/src/feed.ts`.

## Teardown

```bash
terraform -chdir=infra destroy
```

This removes the Interaction Widget, the OAuth client, the group, the CloudFront distribution (which takes a few minutes), the bucket and its files, the WebSocket API, both functions, the rules, the table, the queue, the stand-in queue, buses and tables (if they were created) and the SSM parameters. The KMS key is scheduled for deletion after 7 days. Tear down module 09 before modules 07, 06, 01 and 12. Then confirm:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module 09-agent-app
```

## Cost

Idle cost is about **$1 per month** for the KMS key. CloudFront, S3, API Gateway, Lambda and DynamoDB are billed per use, and the app is about 230 KB.

A 5-minute call with the panel open costs well under a cent: one connection, about 80 to 120 WebSocket messages, and as many push invocations and table reads (checked 2 Nov 2026). Modules 06 and 07's costs per call are in their READMEs.

## Capability status

Everything here is generally available: Genesys Cloud Interaction Widgets, OAuth Authorization Code with PKCE, CX as Code, Amazon API Gateway WebSocket APIs, Amazon CloudFront and Amazon S3. No adapters.

**Demo-only shortcuts:**
- No WAF, access logs or custom domain on CloudFront, and no access logs on the WebSocket API. The functions log every connection and subscription, with IDs only.
- Suggestions and the summary are AI-generated, and transcript insights are automated. The panel labels them as such and never presents them as a diagnosis. The agent reviews every note.
- The edited note is copied, never saved. Nothing AI-written goes into Genesys Cloud without the agent.
- With real patient data, showing transcripts outside Genesys Cloud needs a BAA with AWS, HIPAA-eligible services and your own compliance review. CareConnect makes no compliance claim.

## Optional connectors

None.

## Related Genesys blueprints

- [Client Apps and Interaction Widgets](https://developer.genesys.cloud/platform/integrations/client-apps/).
- [Proof Key for Code Exchange (PKCE)](https://developer.genesys.cloud/authorization/platform-auth/use-pkce).
- [Amazon API Gateway WebSocket APIs](https://docs.aws.amazon.com/apigateway/latest/developerguide/apigateway-websocket-api.html) (AWS documentation).
