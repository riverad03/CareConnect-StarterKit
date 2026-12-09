# Usability dry runs (E1, E17, E18)

> **Demo only.** CareConnect uses synthetic data. It is not HIPAA compliant as delivered and is not production ready. Using real PHI needs BAAs with AWS and Genesys, HIPAA-eligible services and your own compliance review. Never type, upload or load real patient data during a dry run.

This folder is not a scenario pack (it has no `pack.yaml`). It holds three self-guided runs that check whether CareConnect's docs work for someone new (BUSINESS_INTENT.md Section 7.2). Anyone can run them, and the results tell the maintainers which docs to improve. Each file has the instructions, a checklist and a short form for your results.

| File | Eval | What you do | Pass rule (proposed thresholds) |
|---|---|---|---|
| [e1-timed-deploy.md](e1-timed-deploy.md) | E1 Time to deploy | Deploy from a fresh clone using only the README, timed | One module ≤ 30 min; full journey ≤ 1 working day |
| [e17-adapt-a-module.md](e17-adapt-a-module.md) | E17 Documentation usability | Adapt one module to a different use case using only its README | You get to the "done when" result without help; all required README sections present |
| [e18-demo-delivery.md](e18-demo-delivery.md) | E18 Narrative and demo | Deliver the demo with the demo script to an audience of three or more | Average story-clarity rating ≥ 4 of 5; the presenter names the module behind each step |

## Who can take part

Anyone who didn't build CareConnect: builders, architects, solution consultants, students. E1 and E17 measure whether the docs work without the authors, so they're most useful from someone new to the repo. You can do more than one.

## Before you start

1. Pick an eval (E1, E17 or E18).
2. For E1 and E17 you need your own Genesys Cloud org and AWS account (a sandbox you may deploy into and tear down), with the org features in the root [README.md](../../README.md#what-you-need-in-each-account) for the modules you'll use.
3. For E18 you need a running deployment of your own (from E1 run B, or RUNBOOK.md) and an audience of three or more people: colleagues, a customer team, a meetup.
4. Block the time: about 1 hour for one module (E1 or E17), one working day for the full journey (E1), 1 hour for a demo (E18) plus 30 minutes to rehearse.

## During a run

- Use only the documents the eval names. If you get stuck, note where and for how long before looking elsewhere or asking for help, and mark "help needed: yes" on the form. That's useful: it tells us which doc to fix.
- Synthetic data only: the patients come from the scenario pack. Use made-up details for anything you type.
- Keep secrets out of the forms, issues and screenshots (OAuth client secrets, connector passwords).
- Tear down what you deployed when you're done (RUNBOOK.md section 7, or the module README's Teardown section).

## Sharing your results

Open an issue in the CareConnect repository titled `Dry run E1: <module or journey>` (or E17, E18) and paste the completed form. No names needed, no patient values, no secrets, no screenshots that show either. Findings that point at a doc become fixes to that README, RUNBOOK.md or demo script. The thresholds are marked (proposed) in BUSINESS_INTENT.md (Section 10.2) and may change as results come in.

## Capability status of what you'll see

Check BUSINESS_INTENT.md Section 6.2 before each run; it is the source of truth, and CareConnect v1 builds only the generally available (GA) path.

| Capability | Status | What CareConnect uses |
|---|---|---|
| Genesys Cloud AVA (agentic virtual agent, APT-2) | GA | Used directly in step 2 (module 03), with data action tools into module 08 |
| Navigator | Not GA (expected before Jan 2027) | Step 1 routes on intent in an Architect inbound flow (module 01) |
| Orchestrator | Not GA (expected before Apr 2027) | Step 4 uses an Architect workflow that calls an AWS Step Functions triage (module 05) |
| AVA A2A | Not shipped | Step 3 uses a data action to a bridge Lambda (A2A client) that calls an A2A agent on Amazon Bedrock AgentCore Runtime (GA) (module 04) |
| AVA expanded MCP connectivity | Announced, timing to confirm | AVA tools are data actions (module 08) |
| Lakehouse data extraction | GA, needs the org's Lakehouse licence | Step 8 reads the analytics conversation details jobs and details query APIs (module 11) |
| AI Control Plane | GA, configured in the Genesys Cloud UI (no public API) | A documented manual step (module 12) |

Non-GA capabilities sit behind adapter flags in the parameters file that default to the GA path. Don't present a non-GA capability as available.

## Still open (not part of these dry runs)

- E4 retarget: deploying to a second Genesys org and AWS account by changing only the parameters file. If you have run CareConnect in more than one org and account, a dry-run issue for it is welcome.
- Publishing on the Genesys Developer Center (Builders Hub): blueprint format and publishing unit (BUSINESS_INTENT.md Section 10.2).
