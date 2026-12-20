# 01 · Intelligent front door

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**Verify first, then route.** A patient starts a web messaging conversation and says what they need in their own words. Genesys Cloud's natural language understanding detects the intent. The bot verifies the patient against an EHR in AWS through data actions, asking for more detail only when two records match. The conversation then carries the patient reference and intent to the right queue, so nobody has to start over.

What to copy:

- A **digital bot flow** that combines NLU intents with a quick-reply menu, and maps each intent to a reusable task.
- A **verification loop** with disambiguation and a retry limit. It fails closed: if the data action fails, the patient goes to a person.
- **Context as participant data** (`careconnect.*`) set in the inbound message flow, which also does the transfer, so it runs on every exit path.
- **Flows as templates.** Every word the bot says, every intent and every queue comes from configuration. Swap the scenario and the code stays the same.

**Where Genesys meets AWS:** [`infra/flows.tf`](infra/flows.tf#L9-L11), where the bot flow's "Verify with the EHR" step is wired to module 08's data actions, which run the EHR functions in AWS.

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below.

## Where it fits in the journey

**Step 1, intelligent front door.** It runs before any self-service (step 2) or triage (step 4). Later modules read the participant data it sets.

| Participant data | Value |
|---|---|
| `careconnect.journey_step` | `1`; `2` when web messaging hands a verified patient to module 03's self-service assistant |
| `careconnect.intent` | Detected intent ID, or the fallback |
| `careconnect.verified` | `true` or `false` |
| `careconnect.patient_ref` | Opaque, session-scoped EHR reference (verified patients only) |
| `careconnect.reason_code` | Why the conversation went to a person: `not_found`, `multiple_matches` or `attempts_exceeded` (unverified patients only) |

Participant data never contains the patient's answers: no name, date of birth or ZIP code.

The module also creates the **wrap-up codes** from the scenario pack (`steps/7-follow-up.yaml#wrap_up_codes`), named "<name> (<deployment>)", and puts them on its queues with wrap-up mandatory. Their IDs are published to SSM as `wrapup_code_ids`. Module [02-event-streaming](../02-event-streaming/) reacts when an agent picks one (journey step 7).

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  P["Patient (Messenger)"] -->|"1"| WD["Web messaging deployment"]
  WD --> IM["Inbound message flow"]
  IM -->|"2"| B["Digital bot flow<br/>NLU intents + digital menu"]
  B -->|"3. verify_patient, get_patient_context"| DA["Module 08 data actions<br/>(Web Services, HTTPS)"]
  DA --> EHR["Module 08 EHR on AWS"]
  B -->|"4. outputs: intent, procedure_id, verified, patient_ref, reason, queue"| IM
  IM -->|"5. careconnect.* participant data"| C["Conversation"]
  IM -->|"6. transfer"| Q["Queue: per intent, or patient services with the reason"]
  IM -.->|"4a. verified + self-service intent: intent, procedure_id (IDs only)"| SS["Module 03 AVA bot flow (optional)"]
  SS -.->|"careconnect.handoff_route, or end"| IM
  IM -.->|"red flag in the first message"| Q
```

1. The patient opens the Messenger on the test page and types a message. The web messaging deployment starts the inbound message flow.
2. The inbound flow calls the front door bot flow. The bot greets the patient and detects the intent from free text or a quick-reply button.
3. The bot asks for the verification factors (from configuration) and calls module 08's `verify_patient`. If two records match, it asks for a disambiguation factor and calls again. Once the patient is verified, it calls `get_patient_context` and greets them by first name. Otherwise it retries up to the limit.
4. The bot returns its outputs: intent, procedure ID (empty when none was recognised), verified, patient reference, reason code and target queue.
   - 4a. Optional, with module 03 deployed: if the patient is verified and the intent is one of module 03's self-service intents, the inbound flow sets `careconnect.journey_step = 2`, says the scenario's `before_assistant` line (the assistant is next, not a person), and calls module 03's AVA bot flow with `Flow.patient_ref`, `Flow.conversation_id`, `Flow.intent` and `Flow.procedure_id`. The last two are IDs only (`procedure_id` is empty when no procedure was recognised); no patient text is passed, so the patient asks once. When the AVA hands off, it writes `careconnect.handoff_route` and the flow transfers to that queue. When the AVA completes the request, the conversation ends. `frontdoor_self_service = false` turns this branch off.
5. The inbound flow attaches those as `careconnect.*` participant data.
6. It transfers to the intent's queue, or to patient services with the reason when verification failed.

**What it detects, and what it passes on.** An intent with `procedure_templates` in the scenario (health pack: the prior authorization intent) also reads a procedure from the message. The bot flow's NLU has a restricted list entity (`*.ProcedureType`, slot `procedure`) built from the scenario's `procedures` (`steps/3-multi-agent.yaml#procedures`: `id`, `label` and optional `synonyms`). Each item's value is the procedure ID and its synonyms are the label plus the pack's synonyms, so the flow outputs `Flow.out_procedure_id` as an ID from that list, or empty, and never the patient's words. Training phrases come from each template, with `{procedure}` replaced by every name. The inbound flow passes `Flow.intent` and `Flow.procedure_id` to module 03 (which must be applied first, so its bot flow accepts them). Capabilities used: [list entity types in Architect bot flows](https://developer.genesys.cloud/devapps/archy/appendices/bot_flow_nlu_configuration) and the [Call Digital Bot Flow](https://help.genesys.cloud/articles/bot-flow-orchestration/) inputs.
**Red flags first (Slice 4).** Before anything else, the inbound message flow checks the patient's first message against the scenario's red-flag phrases (`rules/red-flags.yaml`). On a match it tells the patient a nurse is coming and transfers to `red_flag_routing.route_to` at once, with `careconnect.intent`, `verified = false` and the `red_flag` reason code. There's no verification and no self-service first. The match is a plain case-insensitive substring check in an Architect expression (`FindString(Lower(Message.Message.body), ...)`), so it can over-escalate but needs no model. Module 05 then triages the conversation from the same words.

**Capability note:** Genesys Cloud only lets voice bot, secure call and common module flows call *secure* data actions. Web messaging flows can't, so module 08's read actions are non-secure for this front door. Their inputs and outputs can appear in Genesys flow execution data, which is acceptable here only because all data is synthetic. Module 08's write actions are secure unless module 03 is deployed, which needs them non-secure (`ehr.secure_write_actions: false`).

## Prerequisites

**Genesys Cloud org**
- An OAuth client (client credentials) with roles to manage Architect flows, queues, web deployments, and integrations and data actions. To run the sandbox tests, it also needs to read conversations and analytics.
- Web messaging available.
- With `frontdoor.voice`: permission to manage call routes (Architect > IVR) and inbound call and voice bot flows, an org phone number, and Genesys Enhanced TTS.
- Optional: your user, to answer routed conversations (`frontdoor.agent_email`).

**AWS account:** read access to SSM Parameter Store, where module 01 reads module 08's outputs and publishes its own.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2, Python 3.12 (via uv). Archy is optional, for validating flow YAML locally.

**Other modules:** [08-ehr-data](../08-ehr-data/) deployed in the same deployment, or its data action names supplied with `ehr_data_actions`. [12-governance](../12-governance/) provides the Genesys credentials secret in the CareConnect repo.

Optional: [03-agentic-self-service](../03-agentic-self-service/). When it's deployed with the same deployment name, verified patients with a self-service intent go to its AVA first, and the flow transfers to `careconnect.handoff_route` afterwards. Deploy 03 before 01, or re-apply 01 after deploying 03. `frontdoor_self_service = false` (a Terraform variable, default `true`) turns this off.

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown. In the CareConnect repo, the order is 12 → set the secret → 08 → load → 01.

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module 01-front-door
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/01-front-door/infra init
terraform -chdir=modules/01-front-door/infra apply
```

Terraform renders both flows from `flows/*.tftpl` into `infra/.build/` and uploads them. Genesys Cloud processes the YAML itself, so you don't need Archy. The bot flow publishes first, because the inbound flow calls its latest published version.

**From a copy of this folder:** write `infra/terraform.tfvars` with the variables in `infra/variables.tf`. The scenario values are `verification`, `intents`, `fallback_intent`, `unverified_route_to`, `prompts`, `queues` and, optionally, `wrap_up_codes`. Set `ehr_data_actions` to your data actions' category and names.

## Try it

```bash
cd modules/01-front-door/infra/.build
python3 -m http.server 8000
# open http://localhost:8000/test-page.html
```

1. Open the chat and type something like "I need to refill my prescription", or tap a button.
2. Give the persona's last name and date of birth. With the CareConnect Health pack, the persona is in `journey/careconnect-health/data/fhir/`; see `organization.yaml`.
3. Expected: "I found more than one match. What is the ZIP code on your account?" A second synthetic patient shares the name and birth date.
4. Give the persona's ZIP code. Expected: "Thanks, Maya. You're verified."
5. Without module 03, the conversation arrives in **CareConnect Patient Services (<deployment>)**. In the agent's participant data you'll see `careconnect.verified = true`, the intent and the patient reference. With module 03 deployed, a refill or booking goes to the AVA first (`careconnect.journey_step = 2`). To see the step 1 routing, apply with `-var frontdoor_self_service=false`, or pick an intent that isn't self-service (for example a billing question).
6. Try an unknown name. After the retry limit, you're handed to a person with `careconnect.reason_code = attempts_exceeded`.

Automated versions: `tests/sandbox/test_step1.py` drives the Web Messaging guest protocol, and `tests/sandbox/test_browser.py` drives the Messenger widget on the test page in Google Chrome (Playwright), as a demo audience would see it. See their docstrings. It drives real guest sessions and checks the participant data and queue. In the sandbox the verification turn took about 1.2–2.4 seconds end to end, including the bot's NLU and two data action calls.

### Voice front door and transcription

Voice gets the same front door as web messaging (Slice 4), and step 5 (live listen and assist, module 06) gets a real call to a nurse. Optional settings:

- **`frontdoor.voice.number`:** an org phone number. The module creates a call route for it, an inbound call flow and a voice bot flow:
  1. The call flow greets the caller (`voice_greeting`), marks the call as CareConnect's (`careconnect.journey_step`, `careconnect.channel = voice`) and calls the voice bot.
  2. The voice bot asks what the caller needs (`voice_ask_intent`) and detects the intent by speech, with the web messaging intents plus each intent's `voice_samples`, and a red-flag intent trained on the scenario's red-flag phrases (in the `voice.red_flag_patterns` phrasings).
  3. A red flag, either that intent or a red-flag phrase in what the caller said, sends the call straight to `red_flag_routing.route_to` without verification. If the bot can't tell what the caller needs after its retries, the call goes to `voice.not_understood_route_to` with its reason code.
  4. Otherwise the call flow verifies the caller **by keypad**: date of birth as 8 digits (MMDDYYYY), then the 5-digit ZIP code, with module 08's `verify_patient` and the scenario's voice verification profile (`voice.verification_profile`). It attaches the same `careconnect.*` data as web messaging and transfers to the intent's queue, or to the unverified queue with the reason.

  Voice uses keypad numbers rather than a spoken last name because speech recognition is unreliable for names. Module 08 keeps a lookup per verification profile for this. Voice uses Genesys Enhanced TTS (`frontdoor_voice_tts_voice`, default `en-US-JennyNeural`), because the built-in engine can't run bot flows. Self-service by voice (module 03's AVA) isn't built.
- **`frontdoor.voice.borrow_from_route`** (demo only): the name of another call route that holds the number. On apply, the module takes the number off that route. On destroy, it gives the number back, unless another route has taken it meanwhile. `src/frontdoor_tools/borrow_number.py` does this with the `GENESYSCLOUD_*` credentials. It needs Python 3 and changes nothing else on that route.
- **`frontdoor.enable_transcription`:** turns on Genesys voice transcription for the CareConnect queues. The org setting must allow queue-level transcription, and call recording must be on: see module 06's Prerequisites.

To try it, call the number while you're On Queue. Say what you need, then key in a synthetic patient's date of birth and ZIP code. Expected: the greeting, the questions, then the call rings in your browser on the intent's queue, with `careconnect.*` participant data on the interaction. Say a red-flag symptom first ("I have chest pain") and the call goes straight to the Nurse Line.

## Try it on its own

**Try set:** the foundation (12 and 08) plus module 01. Module 03 is optional: without it, verified patients are routed to a queue as in step 1.

Deploy the try set (it skips modules already deployed and asks before each apply):

```bash
uv run scripts/try.py 01-front-door --params params/<deployment>.yaml
```

Send sample input, from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m frontdoor_tools.try_it --deployment <deployment> --region <aws-region> \
  --genesys-region <genesys-region> [--text "Hello"] [--wait 20]
```

The driver reads `web_deployment_id` from module 01's SSM outputs, opens a web messaging guest session as the Messenger does, sends `--text` (default "Hello", synthetic text only), and waits up to `--wait` seconds. Expected output: `bot replies: 1` or more and `quick replies: yes` (the bot's greeting and its menu). It never prints reply text. It exits 1 when the bot doesn't answer, and 2 when module 01 isn't deployed. To go further than the greeting, use the Messenger test page in "Try it": verification needs a loaded synthetic patient's answers, typed by you.

**Billable while deployed:** nothing in AWS (SSM standard parameters only). Genesys Cloud web messaging and bot flow sessions come under your org's licensing.

**Participant data it reads:** `careconnect.handoff_route`, written by module 03 when its AVA hands off. Without module 03 it's never set. Module 01 writes `careconnect.journey_step`, `channel`, `intent`, `verified`, `patient_ref` and `reason_code` for later modules ([module contract Section 13](../README.md#13-participant-data)).

**The channel is the lesson here:** the driver is a real web messaging guest, so what you see is the deployed bot flow, inbound flow and data actions answering.

## Adapt it to your use case

All of these are configuration (in the CareConnect repo, `journey/<pack>/steps/1-front-door.yaml` and `organization.yaml`):

- **Intents:** `id`, `label` (also the quick-reply button), `samples` (NLU training phrases) and `route_to` (a queue ID).
- **Verification:** `primary_factors`, `disambiguation_factors` and `max_attempts`. Supported factors are `family_name`, `given_name`, `birth_date`, `postal_code` and `phone`. Add an `ask_<factor>` prompt for each.
- **Wording:** `prompts`. `{first_name}` and `{intent}` are placeholders. Prompts can't contain double quotes.
- **Queues:** `organization.yaml#queues`.

To verify against a different system, point `ehr_data_actions` at your own data actions with the same input and output contracts as module 08's `verify_patient` and `get_patient_context`.

## Teardown

With the voice entry and `borrow_from_route`, `destroy` gives the number back to that route.

```bash
terraform -chdir=infra destroy
```

This removes both flows, the web deployment and Messenger configuration, the queues, the wrap-up codes and the SSM parameters. Tear down modules 02, 05 and 09 first (they read the wrap-up codes and queue IDs), and detach or destroy module 03 (its handoff routes point at this module's queues). Genesys Cloud settles deployment deletions asynchronously, so if `destroy` reports the configuration is in use, run it again after a few seconds. Tear module 01 down before module 08. Then confirm with `uv run scripts/release/teardown_scan.py --deployment <deployment> --module 01-front-door`.

## Cost

AWS cost is $0: module 01 creates only SSM standard parameters. Genesys Cloud usage (web messaging, bot flow sessions) comes under your org's licensing.

## Capability status

| Capability | Status | Path used |
|---|---|---|
| Digital bot flows with NLU, web messaging, data actions | GA | Used directly |
| Genesys Cloud Navigator | Expected GA before January 2027 | Adapter flag `adapters.navigator`. Only `architect_inbound_flow` is built in v1 |
| Voice bot flows (speech NLU), Genesys Enhanced TTS | GA | Voice front door (Slice 4): intent by speech, red flags, keypad verification. Self-service by voice isn't built |

**Demo-only shortcut:** the Messenger allows all domains, because Genesys Cloud doesn't accept `localhost`. Set `messenger_allowed_domains` before putting the page anywhere public.

## Optional connectors

None.

## Related Genesys blueprints

- [Genesys Cloud blueprints](https://developer.genesys.cloud/blueprints/): search for "digital bot" and "web messaging".
- [Archy flow authoring with YAML](https://developer.genesys.cloud/devapps/archy/flowAuthoring/).
- [Web Messaging guest API](https://developer.genesys.cloud/commdigital/digital/webmessaging/websocketapi), which the sandbox tests use.
