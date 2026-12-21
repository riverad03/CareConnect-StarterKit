# Parameters

One parameters file per deployment retargets CareConnect to a Genesys org and AWS account without source edits. The schema and `example.yaml` are committed; your own parameters files are git-ignored.

Secrets never go in a parameters file. Store them in AWS Secrets Manager and reference them by name.

## Files

| File | What it is |
|---|---|
| `schema.json` | The JSON Schema for a parameters file. `uv run scripts/params.py validate params/<d>.yaml` checks a file against it and against `capabilities.yaml`. |
| `example.yaml` | A complete file with the defaults. Copy it to `params/<d>.yaml` (git-ignored). |

| `capabilities.yaml` | Which optional paths this version of CareConnect has built. `validate` refuses a parameters file that picks a path not listed as built. Edit it only when a path is built and tested. |

## The `investigation` block (module 04, on by default)

The evidence investigation is part of module 04 and is on by default. When a fact the patient's structured record can't answer decides a prior authorization check, a bounded search of synthetic documents proposes evidence and a prior authorization reviewer decides. It is sandbox-tested with synthetic data. It is demo only, not production ready and not HIPAA compliant as delivered. It deploys when `investigation.enabled` is true (the default) and the scenario pack has an `investigation` block (`steps/3-multi-agent.yaml#investigation`). Reviews go to the Prior Authorization Specialist queue, and any user who holds the pack's reviewer role can decide them, so no named reviewer is needed. Module 04's README has the design, cost and rollback.

| Key | Default | What it does |
|---|---|---|
| `enabled` | `true` | Turns the feature on. Off: module 04 behaves as before and module 03 keeps the version 1 check. Needs `capabilities.yaml` `investigation.deploy_built: true`. |
| `admit_new_requests` | `true` | Whether new investigations are accepted. Set `false` to drain before turning `enabled` off: the version 2 routes stop admitting, open reviews can still be decided or expire, and nothing is decided on anyone's behalf. |
| `verifier_enabled` | `false` | Adds a separate model check of each piece of evidence. Off: each review shows "verifier: unavailable", which never counts as a pass. Needs `enabled`. |
| `model_id` | `null` | The Bedrock model or inference profile for the investigator and the verifier only (pattern `^[a-z0-9.:-]+$`). `null` uses `ai.model_id`. Patient-facing calls always use `ai.model_id`. A larger model costs more per investigation. |
| `live_connectors_enabled` | `false` | Reads documents through an AgentCore Gateway (MCP) target instead of the built-in local tools. Needs `enabled` and `capabilities.yaml` `investigation.live_connectors_built: true`. |
| `reviewer_user_id` | `null` | Optional. The Genesys Cloud user ID (a lowercase UUID) of a prior authorization reviewer. Never a patient's identifier. It is only the review workitem's preferred agent and never limits who can decide: reviews belong to the queue, and any holder of the reviewer role can list, view and decide them. With `null`, there is no preferred agent. |
| `panel_member_ids` | `[]` | Optional list of Genesys Cloud user IDs (lowercase UUIDs, staff only). Module 04 creates a group with these people (plus `reviewer_user_id` when set), and the review panel (an Interaction Widget on web chats in the review queue) is shown only to that group. The group decides who **sees** the panel, not who may read or decide a review: that is the reviewer role, checked on every call. With `[]` the group has no members: add people to it in Genesys Cloud. |
| `manage_reviewer_role` | `true` | Module 04 creates and owns the reviewer role (the pack's `investigation.review.role_name`) in Genesys Cloud, with only the permissions a reviewer needs: read the chat, send a message into it, and view, edit, accept and assign workitems. `false`: you manage the role yourself. Needs `enabled`. |
| `reviewer_role_import_id` | `null` | Optional. The ID of a role that already exists in the org under the pack's reviewer role name (a lowercase UUID, from Admin > Roles). The next module 04 apply imports it, and Terraform then owns its permission list (it adds the permissions above and removes any it does not list). `null`: create a new role. Needs `manage_reviewer_role`. |
| `monthly_budget_usd` | `null` | Optional. A monthly AWS Budgets limit in USD for module 04, filtered to the cost allocation tag `careconnect:module=04-multi-agent`. `null`: no budget is created. Needs `enabled` and `budget_alert_email`. The tag must be **activated as a cost allocation tag** in Billing (Cost allocation tags, user-defined tags; about 24 hours) or the budget sees no cost. The budget only alerts; it stops nothing. |
| `budget_alert_email` | `null` | Optional. The address that gets an alert when actual spend passes 80% and 100% of `monthly_budget_usd` (a person or shared mailbox, never patient data). Set both keys or neither. |
| `bridge_warmup_minutes` | `null` | Optional (1 to 60). Every this many minutes an EventBridge Scheduler schedule invokes module 04's bridge with a warm-up event `{"careconnect_warmup": true}`. The bridge answers it at once: it loads its code and calls nothing (no EHR, no Genesys Cloud, no model, no task) and logs an outcome only. It shortens the first patient call after a quiet spell (about 1.8 s against 0.4 s warm). `null`: no schedule and no cost. Needs `enabled`. Cost at 5 minutes: about 8,600 invocations a month, about $0.05 a month at most (Scheduler's free tier covers the schedule). It is a ping, not provisioned concurrency. |
| `caps.tool_calls` | `14` | Most tool executions in one investigation (1 to 20). |
| `caps.model_turns` | `10` | Most model turns (1 to 16). |
| `caps.seconds` | `45` | Most seconds of wall-clock time (5 to 120). |
| `caps.tokens` | `70000` | Most input plus output tokens, a cost ceiling (1000 to 200000). |

The caps exclude the human review. The loop stops at the first cap it reaches (module 04's README, "Caps", says what happens then). The defaults are what the gold set needed in the sandbox: a Haiku 4.5 model needed up to 9 model turns, so the defaults are 14 tool calls, 10 model turns, 45 seconds and 70,000 tokens. A typical investigation uses 4 to 5 turns and 15,000 to 17,000 tokens; the caps are a ceiling, not the usual cost. Check the cost before you raise them.

`validate` refuses `verifier_enabled` or `live_connectors_enabled` without `enabled`, and `enabled` or `live_connectors_enabled` when `capabilities.yaml` doesn't list the path as built.

### The `investigation` flags in `capabilities.yaml`

A flag says only that a path is built and tested, so a parameters file may turn it on. It never turns anything on by itself. `example.yaml` turns `enabled` on (the default) and keeps `live_connectors_enabled` false.

| Flag | Meaning |
|---|---|
| `investigation.deploy_built` | The infrastructure (the state machine, the task and review tables, the document bucket, the investigator runtime and the review API) is built and sandbox-tested. Allows `investigation.enabled: true`. |
| `investigation.live_connectors_built` | The AgentCore Gateway documents target (module 04's `connector` function) is built and sandbox-tested. Allows `investigation.live_connectors_enabled: true`. |

### What else the investigation needs

- Module 12 deployed with its evidence guardrail (module 12's README). The pack's `governed_ai.evidence_excluded_topics` lists the denied topics that guardrail leaves out.
- Module 08 deployed with the step 3 inputs, and the pack's synthetic documents loaded with `uv run scripts/load_documents.py params/<d>.yaml`.
- Module 03 re-applied after module 04, with the pack wording `investigation.ava`, so the AVA uses the version 2 tools.
- The pack's `investigation.escalation.queue` (a queue key from `organization.yaml`, created by module 01) for where an unknown result's workitem goes. It isn't a parameter: it comes from the scenario pack. Module 04 reads module 01's queue ID at run time, so it needs no value from you. Without it the workitem waits in module 04's workbin.
- `ai.red_team_entry_points: true` in a test deployment, so the E10 harness can reach the investigator and the verifier.
