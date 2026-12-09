# E17 dry run: adapt a module using only its README

> **Demo only.** Synthetic data only. CareConnect is not HIPAA compliant as delivered and is not production ready. Never load or type real patient data, also not in your adapted copy.

**What E17 measures** (BUSINESS_INTENT.md Section 7.2): builders outside the build team adapt one module to a different use case using only its README. Target (proposed): every reported run succeeds without help, and every required README section is present.

## The task

Adapt one module to a use case it doesn't ship with, using only that module's README (mainly its **Adapt it to your use case** section, plus **Deploy**, **Try it** and **Teardown**). Pick one of these, or choose your own:

| Module | Suggested use case | Done when |
|---|---|---|
| [10 Proactive engagement](../../modules/10-proactive-engagement/README.md) | New reminder wording for a different follow-up (for example a reminder to book an annual check-up after a visit), sent after a different delay | The changed reminder arrives on module 10's inbox page after a wrap-up with the matching code. Needs a deployment where modules 12, 08, 01 and 02 already run (see its Prerequisites), so plan more time |
| [08 EHR data](../../modules/08-ehr-data/README.md) | A new bookable service with its own weekly hours (for example a vaccination clinic on two mornings a week) | `list_available_slots` offers the new service's slots in its hours, and booking one through `prepare_appointment` and `confirm_change` works (on each data action's Test tab; booking needs the module's write operations turned on). Deploys alone; the quicker choice |

Work in a copy of the module outside the repo (`cp -R modules/<NN-name> ~/my-adaptation`, or `uv run scripts/copy_out.py <NN-name>` to check the copy's tests pass first), or in a fork, so the CareConnect repo stays unchanged. Use your own Genesys org and AWS account. Keep reminder and service wording free of clinical details and real names.

## Checklist

Before:

- [ ] Your own Genesys Cloud org and AWS account, with the module's **Prerequisites** met
- [ ] The module deployed once as shipped (or deploy it as part of the task and note the time separately)
- [ ] The feedback form below open; a clock or timer

During:

- [ ] Note the time you start reading the README
- [ ] Note each README section you use
- [ ] When you get stuck, note where and for how long before asking for help
- [ ] Run the module's tests in your copy if you changed code (its README's Deploy or Adapt section says how)

After:

- [ ] Show the "done when" result (or describe why it didn't work)
- [ ] Tear down with the README's **Teardown** section
- [ ] Open a results issue with the form (see [README.md](README.md#sharing-your-results))

## Capability status of what you adapt

Only generally available (GA) paths are built. Modules 08 and 10 use GA features only: Genesys Web Services data actions, agentless messaging through open messaging, EventBridge Scheduler and DynamoDB. Module 10's voice and SMS channels need org features (outbound PSTN calling, an SMS number) that many orgs don't have; open messaging is the default. For the other modules, see [README.md](README.md#capability-status-of-what-youll-see) in this folder. E4 (retarget) and the Builders Hub format are still open and not part of this run.

## Feedback form (paste into your results issue)

Date: ___

| Question | Answer |
|---|---|
| Module | |
| Use case you adapted it to (one line) | |
| Time from opening the README to "done when" (minutes) | |
| Did it work? (yes / partly / no) | |
| README sections you used (tick): What this demonstrates, Where it fits in the journey, Architecture, Prerequisites, Deploy, Try it, Adapt it to your use case, Teardown, Cost, Capability status, Optional connectors, Related Genesys blueprints | |
| Where you got stuck (section and what was missing or unclear) | |
| Help needed? (y/n; if yes, about what) | |
| Anything you had to read outside the README (file or page) | |
| One change to the README that would have helped most | |

## Pass rule

- A run succeeds when the adapted module reaches its "done when" result using only its README, **without help**.
- The module's README has every required section: `uv run scripts/check_readmes.py` passes on the repo.
- E17 passes when **3 of 3** reported runs succeed. The threshold is proposed (BUSINESS_INTENT.md Section 10.2).
