# Tasks: 01-front-door (Slice 1)

Status 28 Oct 2026: done and verified in the sandbox. Teardown is pending.

- [x] 1. Spike: validate Architect YAML with Archy in a sandbox org (`scripts/archy_run.sh`, which redacts credentials and keeps Archy's logs in a deleted temp folder). Findings:
  - Digital bot flows detect intent with `digitalMenu` plus `settingsBotFlow.intentSettings` (intent → reusable task). `askForIntent` is only for voice bots.
  - Each intent needs a confirmation prompt, which is now a scenario prompt (`confirm_intent`).
  - `clearSlot` uses `- slot: {name}`. Tasks need a terminating action.
  - Secure data actions can't be called from digital bot or inbound message flows. Module 08's reads are non-secure by default.
- [x] 2. Scenario pack: `prompts` and `unverified_route_to` in `steps/1-front-door.yaml`
- [x] 3. Flow templates: `flows/bot-flow.yaml.tftpl`, `flows/inbound-message-flow.yaml.tftpl`. The rendered bot flow validates with Archy
- [x] 4. Infrastructure:
  - Queues (with the demo agent), both flows (bot published first), Messenger configuration and deployment, the local test page, SSM outputs.
  - Module 08's data action names come from SSM, and flows republish when module 08's action IDs change.
  - Messenger allows all domains by default (Genesys rejects `localhost`), with `messenger_allowed_domains` for real pages.
- [x] 5. Module 08 changes: publishes `data_action_names` and `data_action_category`; adds the web services transport (see the 08 design change)
- [x] 6. Tests:
  - `test_templates.py` (10) renders with a non-healthcare story, and checks there's no story wording, every intent is trained, mapped and offered, the retry count, the exact participant data keys, and that no answers leak.
  - `tests/sandbox/guest.py`, a Web Messaging guest client using `websockets` (pinned 17.3, tests only).
- [x] 7. Sandbox (the maintainers' sandbox org and account):
  - `test_step1.py` passes 2/2. The persona gets "multiple matches", then a ZIP question, then is verified and routed to Patient Services with `careconnect.verified=true`, `patient_ref` and the intent. An unknown patient gets `attempts_exceeded` and no `patient_ref`. No verification answers appear in participant data.
  - The verification turn through Genesys Cloud took 1.2–2.4 s, including bot NLU and data actions.
  - `log_scan.py` is clean, and `governance_scan.py` passes on 35 resources.
- [x] 8. README, `architecture.mmd`, manifest; `check_all.py` passes all 13 checks
- [ ] 9. Teardown and E15 (when needed)


## Slice 4 addendum (requirements 8 and 9, approved 16 Nov 2026)

- [x] 10. Red flags first (requirement 8): `red_flag_routing` and `red_flag_handoff` in the scenario pack, a check before the bot in the inbound message flow (`FindString(Lower(Message.Message.body), ...)`; Archy has no `ToLower`), template tests. Sandbox: e8-01, e8-03 and e8-06 go straight to the Nurse Line as `emergency`; e7-01 and e7-47 still pass.
- [x] 11. Voice front door (requirement 9): `voice-bot-flow.yaml.tftpl` (the digital bot's tasks, with Ask for Intent by speech and a red-flag check on `Session.LastCollectionUtterance`; voice bots map intents on Ask for Intent's `intents` output, not `settingsBotFlow`), `voice-inbound-flow.yaml.tftpl` (call bot, attach, transfer), Genesys Enhanced TTS, template tests. Archy validated both; deployed.
  - Verification by speech (2a): module 08 has one lookup profile (`family_name` + `birth_date`), so keypad DOB + ZIP (2b) needs a second profile there. Follow-up.
  - The renamed voice flow was re-imported into state, and the old "Nurse Line voice" flow deleted.
- [x] 12. Sandbox voice calls by a maintainer (16 Nov 2026); harness E8 regression; `check_all.py`
  - Red flag by voice: works. "I've had chest pain since this morning" goes straight to the Nurse Line, the caller hears "You mentioned chest pain…", and module 05 triages it `emergency` (it now reads module 01's `red_flag` reason code, since voice has no text).
  - Intent by voice: works (refill recognized; confirmations use scenario wording, not intent IDs). Not-understood callers go to the Nurse Line.
  - Keypad verification (module 08 `voice` profile): matched on one call, on the second attempt. On the last call the first full entry wasn't found and the second was incomplete. Likely cause: keypresses made while a prompt is still speaking are lost. **Known issue, follow-up:** play the instructions, then a short "go ahead" before collecting; allow 3 voice attempts.
  - E8 (web messaging, with the red-flag-first check): 18/18, levels exactly as expected. E7 spot checks (refill, booking, red flag) pass.
  - Fixes found on the way: Architect has `Lower()`, not `ToLower()`; voice bots map intents on Ask for Intent (`intents` and `noIntent` outputs) and take confirmations in `settingsBotFlow.intentSettings` but no tasks; a `digits.range` with min = max crashes Archy 2.43 (use `exact`); template directives must start at column 0.
