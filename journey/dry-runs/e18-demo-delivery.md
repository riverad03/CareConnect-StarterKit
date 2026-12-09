# E18 dry run: deliver the demo with the demo script

> **Demo only.** Synthetic data only. CareConnect is not HIPAA compliant as delivered and is not production ready. Say so to the audience, and never type real patient data during the demo.

**What E18 measures** (BUSINESS_INTENT.md Section 7.2): people outside the build team deliver the demo using the demo script. Targets (proposed): an average story-clarity rating of at least 4 of 5, and every presenter can name the module behind each step.

## The task

Deliver the 8-step CareConnect journey to an audience of three or more people (colleagues, a customer team, a meetup) (about 45 minutes plus questions), following a demo script:

- [journey/careconnect-health/demo-script.md](../careconnect-health/demo-script.md) on a deployment running the default pack, or
- [journey/careconnect-labs/demo-script.md](../careconnect-labs/demo-script.md) on a deployment running `careconnect-labs` (step 2 shows lab-result status and a clinician callback instead of a refill). If that deployment has no phone number, show step 5 on the one that has it.

Use your own running deployment. Afterwards the audience fills in the audience form and you take the presenter quiz.

## Presenter checklist

Before (the day before, and again 30 minutes before):

- [ ] Rehearse once with the demo script and each module README's **Try it** section
- [ ] Make sure no evals are running on the deployment, and keep your agent **Off Queue** until the demo starts (eval runs and leftover chats otherwise reach you)
- [ ] Clear leftover test chats: `uv run scripts/release/clear_queues.py --deployment <d> --region <aws-region> --genesys-region <genesys-region>` lists them; add `--apply` to disconnect them (it never touches a conversation with an agent connected)
- [ ] Decide whether eval-created EHR records should be reset first (`scripts/release/reset_eval_records.py` lists them by default; review the list before you delete anything with `--apply`)
- [ ] Open module 01's test page, the Genesys Cloud workspace (reload it if module 09 was re-applied), module 10's inbox page, and the Athena console on workgroup `careconnect-<d>-11`
- [ ] For step 8, run module 11's ingest after your rehearsal chats, or show the queries on the rehearsal data
- [ ] Have the persona's verification details from the pack's `organization.yaml` at hand; they are synthetic

During:

- [ ] Say at the start that every person and record is synthetic and that CareConnect is a demo, not HIPAA compliant as delivered
- [ ] Go **On Queue** on the CareConnect queues only for the steps that need an agent (4, 5 and 7), then back **Off Queue**
- [ ] Point out that AI output is labeled AI-generated and is never a diagnosis or clinical advice
- [ ] Name the module(s) behind each step as you go (the demo script's headings list them)
- [ ] Describe capabilities by their status (below); don't present a non-GA capability as available

After:

- [ ] Go **Off Queue**, and run `clear_queues.py` again (list, then `--apply`)
- [ ] Hand out the audience form before people leave
- [ ] Take the presenter quiz without notes
- [ ] Open a results issue with the forms and the quiz (see [README.md](README.md#sharing-your-results))

## Capability status to state in the demo

Only generally available (GA) paths are built (BUSINESS_INTENT.md Section 6.2):

- Step 2 uses the Genesys Cloud AVA (GA) with data action tools into module 08.
- Step 1 routes on intent in an Architect inbound flow; Navigator isn't GA yet.
- Step 3 delegates through a data action bridge to an A2A agent on Amazon Bedrock AgentCore Runtime (GA); native AVA A2A isn't shipped yet. AVA MCP connectivity is announced, not used.
- Step 4 runs an Architect workflow with an AWS Step Functions triage; Orchestrator isn't GA yet.
- Step 8 reads the analytics conversation details jobs; the Lakehouse source waits on the org's licence.
- The AI Control Plane (step 6) is set up by hand in the Genesys Cloud UI; it has no public API.

E4 (retarget to a second org and account) and the Builders Hub publishing format are still open; don't promise them.

## Audience form (one per person)

Date: ___  Your role: ___

Rate how clearly the demo showed what happens and why it matters: 1 = unclear, 5 = very clear.

| Step | What it shows | Clarity (1–5) | Comment |
|---|---|---|---|
| 1 | Front door: intent and verification | | |
| 2 | Agentic self-service (AVA) | | |
| 3 | Multi-agent collaboration (A2A) | | |
| 4 | Triage orchestration | | |
| 5 | Real-time listen and assist | | |
| 6 | Governed AI | | |
| 7 | Event-driven follow-up | | |
| 8 | Insights | | |
| **Overall** | The whole story | | |

What was the clearest part? ___  What was confusing or missing? ___

## Presenter quiz (without notes)

For each step, name the module or modules behind it.

| Step | Module(s) |
|---|---|
| 1 Front door | |
| 2 Self-service | |
| 3 Multi-agent | |
| 4 Orchestration | |
| 5 Agent experience | |
| 6 Governance | |
| 7 Follow-up | |
| 8 Insights | |

**Answer key** (the module map in the root [README.md](../../README.md#the-journey-and-the-modules)): 1 → 01 front door, 08 EHR data · 2 → 03 agentic self-service, 08 · 3 → 04 multi-agent, with 03 and 08 · 4 → 05 orchestration · 5 → 06 transcription and sentiment, 07 agent assist, 09 agent app · 6 → 12 governance · 7 → 02 event streaming, 10 proactive engagement · 8 → 11 Lakehouse analytics. Numbers or names both count. The ServiceNow connector (step 3) is optional and not needed for a correct answer.

## Pass rule

- **Story clarity:** the average of every audience member's **Overall** rating, across the three deliveries, is **≥ 4 of 5**. Per-step ratings show which step to improve.
- **Modules:** the presenter names, for every step, the module(s) in the answer key.
- E18 passes when three presenters have delivered and both rules hold. The thresholds are proposed (BUSINESS_INTENT.md Section 10.2).
