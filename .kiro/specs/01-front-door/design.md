# Design: 01-front-door (Slice 1)

Implements `requirements.md` in this folder.

## Overview

```mermaid
sequenceDiagram
  participant P as Patient (Messenger)
  participant IM as Inbound message flow
  participant B as Digital bot flow (NLU)
  participant DA as Module 08 data actions
  participant Q as Queue
  P->>IM: new conversation
  IM->>B: call bot flow
  B->>P: "How can we help today?"
  P->>B: "I need to refill my prescription"
  Note over B: Ask for Intent -> intent_id
  B->>P: ask primary factors (family name, date of birth)
  B->>DA: verify_patient
  alt multiple_matches and needs_disambiguation
    B->>P: ask disambiguation factor (postal code)
    B->>DA: verify_patient (all factors)
  end
  alt matched
    B->>DA: get_patient_context
    B->>P: "Thanks, Maya."
  else not_found, retries left
    B->>P: "I couldn't find that, let's try again"
  end
  B-->>IM: outputs: intent_id, verified, patient_ref, reason_code, route_queue
  IM->>IM: Set Participant Data (careconnect.*)
  IM->>Q: Transfer to ACD (route_queue)
```

There are two Architect flows, following the reference project's lesson: the bot flow does the conversation, and the inbound message flow sets participant data and transfers. Transfers inside a bot flow don't run on every exit path.

## Layout

```
modules/01-front-door/
├── README.md, module.yaml, architecture.mmd, pytest.ini
├── flows/
│   ├── bot-flow.yaml.tftpl              # digital bot flow template (no story wording)
│   └── inbound-message-flow.yaml.tftpl  # inbound message flow template
├── web/test-page.html.tftpl             # local Messenger test page
├── infra/  versions.tf variables.tf main.tf queues.tf flows.tf messaging.tf outputs.tf ssm.tf terraform.tfvars.example
└── tests/
    ├── requirements.txt
    ├── test_templates.py                # renders templates with terraform console; checks structure and isolation from story wording
    └── sandbox/
        ├── guest.py                     # minimal Web Messaging guest client (websockets)
        └── test_step1.py                # E5 step 1 and E12 through a real session
```

## Story values (scenario pack)

`steps/1-front-door.yaml` gets a `prompts` block, because prompt wording is story content:
- `greeting`, `ask_intent`, `intent_retry`
- `ask_family_name`, `ask_birth_date`, `ask_postal_code`
- `not_found_retry`, `verified` (with `{first_name}`), `handoff`

Module 01's `scenario_inputs`:
- `verification`: `steps/1-front-door.yaml#verification`
- `intents`: `#intents`
- `fallback_intent`: `#fallback_intent`
- `reason_codes`: `#reason_codes`
- `prompts`: `#prompts`
- `queues`: `organization.yaml#queues`

## Component 1: Flow templates

Both flows are Archy YAML rendered by Terraform's `templatefile()` into `infra/.build/`, then deployed with `genesyscloud_flow`. It uploads the file and Genesys Cloud runs Archy server-side, so builders don't need Archy installed to deploy. Templates use only template variables for names, prompts, intents, queues and data actions. A unit test fails if a template contains story words such as `refill`, `prescription`, `Maya` or `CareConnect Health`.

**Bot flow** (`digitalBot`):
- `settingsNaturalLanguageUnderstanding.nluDomainVersion.intents`: one entry per scenario intent, with its sample utterances. Intent name is the scenario `id`.
- Flow variables. Outputs: `Flow.out_intent`, `Flow.out_verified`, `Flow.out_patient_ref`, `Flow.out_reason_code` and `Flow.out_route_queue`. Internal: answers and attempts.
- **Ask for Intent:** map the matched intent to `out_intent` and to its route queue, a template-generated `Switch`. No match after the retry gives `fallback_intent`.
- **Verification loop:** up to `max_attempts` iterations of:
  - Ask for the family name (free text) and date of birth (a date the patient types).
  - Normalize the date to `yyyy-MM-dd` with an Architect expression.
  - Call `verify_patient`, branching on `status`.
  - On `multiple_matches` with `needs_disambiguation`, ask the postal code and call again with all factors.
- **On `matched`:** call `get_patient_context`, send `verified` with the first name, set the outputs, and exit.
- **On failure:** set `out_reason_code`, set `out_route_queue` to patient services, send `handoff`, and exit.
- **Data action failure or timeout:** fail closed (`verified=false`, `reason_code=not_found`) and hand off.
- The patient's answers are never echoed, never set as outputs and never put in participant data.

**Inbound message flow** (`inboundShortMessage`):
- `callDigitalBotFlow` with output mapping into flow variables.
- `setParticipantData`: `careconnect.intent`, `careconnect.verified`, `careconnect.patient_ref` (only when verified), `careconnect.reason_code` and `careconnect.journey_step`.
- `transferToAcd` to `Flow.route_queue`, with no failure output (lesson learned), then `disconnect`.

Data actions are referenced by category and name, read from module 08's published `data_action_names`. That's a small module 08 change: publish names alongside IDs.

## Component 2: Queues, agent and messaging

- `genesyscloud_routing_queue`, one per scenario queue, named `"<scenario name> (<deployment>)"`. When `frontdoor_agent_email` is set, a `data "genesyscloud_user"` finds the user by email and adds them as a member.
- `genesyscloud_webdeployments_configuration`: Messenger enabled, `en-us`, no file upload, no co-browse. It's named `CareConnect Front Door (<deployment>)`.
- `genesyscloud_webdeployments_deployment`: points at the inbound message flow, with allowed domains set to `localhost` only for the local test page.
- Test page: `web/test-page.html.tftpl` is rendered to `infra/.build/test-page.html`, with the deployment ID and environment name (`prod-usw2`, the Messenger environment from a region map) from Terraform outputs. Open it with `python3 -m http.server`, because Messenger needs an origin on the allowed list.

## Component 3: Dependencies and parameters

- **Module 08 outputs:** `data_action_names` and the integration category, read from SSM `/careconnect/<dep>/08-ehr-data/*` with `aws_ssm_parameter`. A variable `ehr_data_actions` overrides them for copied modules. Module 01 has no AWS resources of its own besides its SSM outputs, so its AWS footprint is tiny.
- **New parameters block:** `frontdoor.agent_email` (optional, email pattern). `params.py` already rejects non-GA `adapters.navigator` values.
- **Genesys credentials:** from `genesys_env.sh`, which reads module 12's secret.
- **Deploy order:** 12 → set the secret → 08 → load → 01. Module 01's manifest declares `depends_on: 08-ehr-data (data_action_names)`.

## Component 4: Tests

**Unit (CI):** `test_templates.py` renders both templates through `terraform console` with fixture variables, then parses the YAML and checks:
- every scenario intent appears with its utterances
- the retry loop count equals `max_attempts`
- participant data keys are exactly the documented set
- no `setParticipantData` value references an answer variable
- no story words in the templates
- the data action names come from variables

**Sandbox (opt-in), `tests/sandbox/test_step1.py` through `guest.py`:**
1. Open a guest session on `wss://webmessaging.<domain>/v1?deploymentId=<id>` and send `configureSession` with a random token.
2. Send the intent sentence and wait for the bot's prompts, matching on the scenario prompt text.
3. Answer with the persona's details from the scenario pack's synthetic data: family name, birth date and, when asked, postal code. Expect the `verified` prompt.
4. Look up the conversation (Platform API, by the guest's session) and check its participant attributes: `careconnect.verified = true`, `careconnect.patient_ref` matching `^pr_`, `careconnect.intent = prescription_refill`, and no verification answers anywhere in the attributes.
5. Unknown patient: answer with unknown details `max_attempts` times. Expect the `handoff` prompt and `reason_code = attempts_exceeded`.
6. Record the time from sending the date of birth to receiving the next bot message (E12, the verification turn).

Afterwards, `log_scan.py` runs over module 08 (E14) and the governance scan runs over the deployment.

## Spike: validate Architect YAML before Terraform

Some YAML details can't be confirmed from documentation alone, so the first task is a short spike in the sandbox:
- Render the templates.
- Run `archy create` (validate only) against your org with throwaway flow names.
- Adjust until both flows validate.
- Delete the spike flows.

The spike answers these questions:
1. **NLU intents** in `settingsNaturalLanguageUnderstanding`: the exact keys for intents and utterances, plus the Ask for Intent action and its outputs.
2. **Free-text and date questions** in a digital bot flow: which action captures a family name, and whether a builtin date entity gives `yyyy-MM-dd`.
3. **Secure data action outputs:** module 08's actions are `secure = true`. Architect may require secure variables for their outputs, and may not allow secure variables in Set Participant Data or messages. If so, the fallback is a per-action `secure` map in module 08:
   - `verify_patient` stays secure, because its inputs are verification answers.
   - `get_patient_context` becomes non-secure. Its input is only `patient_ref` and its output only a first name and counts.
   - `patient_ref` reaches participant data through a non-secure `get_patient_context` echo field, added to its output schema.

   This is decided by what Architect accepts. Each change is recorded in this design.
4. **Guest API details:** how to get the conversation ID for a guest session (from message metadata or an analytics query), and the shape of bot messages.

If any of these blocks the bot-flow approach, I'll stop and come back to you rather than switch silently to keyword matching.

## Teardown

`terraform destroy` removes the flows, web deployment and configuration, queues and SSM parameters. The reference project's lesson: deleting a Messenger deployment settles asynchronously, so deleting the configuration right after can return 409. Terraform retries are configured with a `depends_on` ordering, and the README notes to re-run `destroy` if it reports that.

## Cost

Module 01 has no AWS resources beyond SSM standard parameters, which are free, so its AWS cost is $0. Genesys Cloud usage comes under your org's licensing.
