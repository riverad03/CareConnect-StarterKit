# E1 dry run: time to deploy

> **Demo only.** Synthetic data only. CareConnect is not HIPAA compliant as delivered and is not production ready. Never load or type real patient data.

**What E1 measures** (BUSINESS_INTENT.md Section 7.2): someone outside the build team deploys from a fresh clone using only the README, and we time it. Targets (proposed): one module ≤ 30 minutes; the full journey ≤ 1 working day.

There are two runs. Do the module run first; the full-journey run is optional and takes a day.

## Run A: one module through the try path

Any module except 10 works (module 10 is tried only in the journey). The time includes the foundation (modules 12 and 08), which `scripts/try.py` deploys with the module.

1. Pick a module whose org features you have (root README, "What you need in each account"). Recommended for a first run: **07-agent-assist** (needs no Genesys channel) or **08-ehr-data** (half of the foundation, tried alone).
2. Start the clock. Clone the repo fresh (`git clone <repo URL>`), open the root README's **Try one pattern** door and the module's README, and follow only those (and the RUNBOOK sections they point to). The path is:
   1. Write and validate a parameters file (`params/<d>.yaml`).
   2. `uv run scripts/preflight.py --params params/<d>.yaml --try <NN-name>`, and fix every fail.
   3. `uv run scripts/try.py <NN-name> --params params/<d>.yaml`, answering `y` for each module of the try set.
   4. Run the driver command `try.py` prints, from the module folder.
3. Stop the clock when the driver's output matches the **Expected output** in the module README's "Try it on its own" section. For module 07 that's the published events line, then `assist table: N SUG# items, red_flag no, summary ready`. For module 08 it's `verify_patient: matched`, then `get_patient_context: ok` with the counts.
4. Tear down with RUNBOOK.md Section 11 step 4: the module, then 08, then 12, with `teardown_scan.py` after each. Teardown isn't timed.

## Run B: the full journey

1. Start the clock. Clone the repo fresh and follow [RUNBOOK.md](../../RUNBOOK.md) from section 1, using the default pack `careconnect-health`.
2. Deploy every module in the RUNBOOK's order (section 5). Leave optional connectors off.
3. Stop the clock when RUNBOOK section 6.1 (try it by hand) works end to end: a refill through the AVA, the knee MRI question (step 3) and the chest-pain red flag.
4. Tear down (section 7), including `teardown_scan.py` for the whole deployment. Teardown isn't timed.

Pause the clock for breaks and for waits outside CareConnect's control (for example a licence or permission request to your org admin), and note them on the timing sheet.

## Checklist before you start

- [ ] A Genesys Cloud org you may deploy into, and your user has the roles you'll give the OAuth client (RUNBOOK.md section 3)
- [ ] The org features for your module(s) (root README, "What you need in each account")
- [ ] An AWS account you may deploy into, in a Region with the services the root README lists; Bedrock model access granted
- [ ] Local tools installed: uv, Terraform 1.9 or later, AWS CLI v2, Node.js 22, jq (connector only), Java 17 (only to regenerate patients)
- [ ] AWS credentials for the right account (`aws sts get-caller-identity`)
- [ ] No CareConnect deployment of the same name already in the account or org
- [ ] This timing sheet open; a clock or timer

## Capability status of what you deploy

Only generally available (GA) paths are built. The AVA (module 03) is GA. Navigator, Orchestrator, AVA A2A and AVA MCP connectivity are not GA: modules 01, 05, 04 and 08 use their GA paths behind adapter flags (an Architect inbound flow, an Architect workflow with Step Functions, a data action bridge to AgentCore Runtime, data actions). Module 11 reads the analytics details jobs, not the Lakehouse. See [README.md](README.md#capability-status-of-what-youll-see) in this folder. E4 (retarget) and the Builders Hub format are still open and not part of this run.

## Timing sheet (paste into your results issue)

Run: A (module ___ ) / B (full journey)  Date: ___

| # | Step | Start | Stop | Minutes | Blocker (what, where in the doc) | Help needed (y/n) |
|---|---|---|---|---|---|---|
| 1 | Clone and install tools | | | | | |
| 2 | Prepare the AWS account | | | | | |
| 3 | Prepare the Genesys org (OAuth client, features) | | | | | |
| 4 | Write and validate the parameters file or variables | | | | | |
| 5 | Store the Genesys secret | | | | | |
| 6 | Deploy (run A: the module; run B: one row per module, add rows) | | | | | |
| 7 | Load the synthetic patients (module 08 / run B) | | | | | |
| 8 | Try it until it works | | | | | |
| | **Total (minus paused time)** | | | | | |

Paused time and why: ___

Which documents did you open besides the README (run A) or the RUNBOOK and module READMEs (run B)? ___

What would have saved you the most time? ___

## Pass rule

- Run A passes when the module's driver output matches its README in **≤ 30 minutes** of active time, foundation included, using only the root README's Try door, the module README and the RUNBOOK sections they link, without help.
- Run B passes when the journey works in **≤ 1 working day** (8 hours) of active time, using only the RUNBOOK and the READMEs it links, without help.
- A run where you needed help doesn't count as a pass, but its timing sheet still tells us which doc to fix.
- E1 passes for a release when the module run passes for every reported run since the last release. The targets are proposed (BUSINESS_INTENT.md Section 10.2).
