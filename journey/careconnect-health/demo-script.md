# CareConnect Health demo script (steps 1–8)

All people and records are synthetic (Synthea). The persona is **Maya Okafor** from `organization.yaml`; she verifies as Okafor, 1968-03-25, ZIP 01906. Use made-up details only. AI output in this demo is labeled AI-generated and is never a diagnosis or clinical advice. Each step reuses the "Try it" section of the module it names; see that README for the commands.

## Step 1: Intelligent front door (modules 01, 08)

1. Open module 01's test page and start a chat. Say "I have a question about my bill."
2. Give the family name and date of birth (Okafor, 1968-03-25).
3. Expected: the record matches more than one patient, so you're asked for a ZIP code. Give 01906.
4. Expected: "Thanks, Maya. You're verified." The conversation carries the patient reference and the `billing_question` intent, and routes to **CareConnect Patient Services**.
5. Talking point: a Web Services data action calls module 08's API in your AWS account (Lambda data actions are a one-variable switch). Swap the EHR backend to HealthLake or an external FHIR server without changing the flow.

**Unhappy path:** give a date of birth that doesn't match. After the retry limit, the conversation routes to a person with reason `attempts_exceeded`.

## Step 2: Agentic self-service (modules 03, 08)

1. In a new chat, say "I need to refill my prescription" and verify as Maya. The front door passes the intent on, so the assistant says it's automated and starts on the refill without asking again.
2. Expected: the assistant lists her three active medications and asks which one. Pick one.
3. It reads the request back and asks for a yes or no. Say "maybe": nothing happens. Say "yes": it confirms.
4. In another chat, ask to book "a primary care visit", choose a time and confirm.
5. Talking point: the EHR enforces the confirmation. `confirm_change` applies a change only after the patient's yes, so no flow or agent can skip it.

## Step 3: Multi-agent collaboration (modules 04, 08)

1. In a new chat, ask once: "Does my knee MRI need approval from my insurance?" Confirm the intent, then verify as Maya. The front door says "Our assistant can check that for you." and passes the intent and the procedure ID to the assistant, which runs the check at once. Maya doesn't repeat the question.
2. Expected: an AI-generated explanation from module 04's agent. Maya's synthetic record has no coverage on file, so the result is "more information needed", and the assistant offers to have a person follow up.
3. Say yes to the summary. Expected: module 08 opens a benefits case (a FHIR `Task`).
4. Talking point: the AVA delegates to an A2A agent on Amazon Bedrock AgentCore. The rules are fictional placeholders, not a payer's policy, and the agent receives only a plan ID, the procedure and yes/no facts.
5. When module 04 was deployed with the investigation on (the default), module 03 was applied after it and the review panel's group has you in it (demo only, sandbox-tested with synthetic data, not production ready): for a synthetic patient whose record can't answer the question, the AVA says that documents need review, asks the patient to hold and hands the chat to the Prior Authorization Specialist queue. The specialist (a user with the reviewer role, in that queue and in the panel group) accepts the chat and the review panel opens next to it. Walkthroughs below. Talking point: AWS searches the documents and proposes evidence, but only a person turns it into a fact, and the unchanged rules then decide. The patient is promised no approval, coverage, payment, call-back or time. See [module 04's README](../../modules/04-multi-agent/README.md#the-review-panel-in-the-genesys-cloud-workspace).
   **Walkthrough A, the record is not enough but a document is (synthetic patient p1).** Verify the chat as p1 (their synthetic verification details come from `data/fhir`; `uv run scripts/load_documents.py params/<d>.yaml --verify-file p1` writes them to `modules/04-multi-agent/.build/try-verify-p1.json`, which you open yourself; they are never printed here). Ask once, "Does my knee MRI need approval from my insurance?", before verifying. The AVA says documents need review and to hold, then hands off. Accept the chat as the specialist. The panel shows the criterion, the passages found in p1's orthopedic note, referral and progress note, with their dates and the AI-generated label, and the verifier's status. Read a quote, type a short reason and click **The documents show it**. The panel shows "Prior authorization is not required" and the fixed wording for the patient. Click **Send to patient** (or **Copy wording** and paste it). The patient sees the wording and the question "Is there anything else I can help you with?". Talking point: a person accepted the document's fact; the rules decided.
   **Walkthrough B, nothing to find (synthetic patient p3 has no documents).** Verify the chat as p3 and ask the same question. The AVA holds and hands off. The panel says "No document evidence found. Nothing here supports an answer." and lists what was searched by tool and count. Click **Ask for more information** (or **Reject this evidence**). The panel shows the fixed "more information is needed" wording to send. Talking point: not finding something is never read as "no"; a person decides what to tell the patient.
   **Walkthrough C, the patient has left the chat (the review's workitem).** Run walkthrough A, but let the patient close the chat before the specialist decides, with nobody having decided. The review's workitem appears in the Prior Authorization Specialist queue. Accept it as the specialist; the panel opens beside the workitem (a second widget, workitems only). Decide as before. The panel shows the result and the fixed wording under "Wording for a follow-up with the patient", with **Copy wording** and no Send to patient, because the patient is no longer in a chat. Talking point: the same person-decides rule holds whether or not the patient is still there. If the patient came back in a new chat while the old one was ending, the specialist keeps the newer chat and its panel; the workitem opens only when that chat ends too.
   **If the patient leaves first.** Close the patient's chat before deciding. When the chat ends, a workitem appears in the same queue ("Evidence review ..."), so the review isn't lost. A review decided before the chat ends has no workitem.

## Step 4: Triage orchestration (modules 05, 01)

1. In a new chat, say "I've had a high fever for two days" and verify as Maya.
2. Go On Queue on the **CareConnect Nurse Line** and answer. Expected: participant data shows `careconnect.triage_level` (`urgent`), the reason and an AI-generated note.
3. In another chat, say "I have chest tightness". Expected: the chat goes to the Nurse Line at once, without verification, with level `emergency` and a raised priority.
4. Talking point: a Genesys workflow calls a Step Functions triage in AWS. Matching triage criteria always routes to a person.

## Step 5: Real-time listen and assist (modules 06, 07, 09)

1. Go On Queue on the Nurse Line and call module 01's number.
2. When the voice bot asks how it can help, say "I'm not feeling well". Key in Maya's date of birth as 03251968, then her ZIP code 01906.
3. Answer the call in the workspace and open **CareConnect assist** from the side panel. If module 09 was applied after you opened Genesys Cloud, reload the browser tab first, or the panel may not be offered.
4. Greet the caller as the nurse first ("Nurse line, how can I help?"); the greeting warms the suggest function. Then, as the patient, say "I ran out of my lisinopril and my ankles are swollen". Expected within a few seconds: the transcript with entity chips labeled automated, the patient's sentiment, and suggestions with their sources.
5. Hang up, but don't pick a wrap-up code yet (finishing wrap-up closes the panel). Expected: an AI-generated draft summary in the panel about 20 seconds later.
6. Talking point: Genesys transcription streams to AWS through EventBridge; Amazon Comprehend Medical and Bedrock run in your account, and logs keep IDs and outcomes only.

## Step 6: Governed AI (module 12)

1. Run module 12's guardrail test (Try it, step 4). Expected: a synthetic name, phone number and date of birth reach the model as `{NAME}`, `{PHONE}`, `{DATE_OF_BIRTH}`, and a diagnosis request gets the blocked message.
2. Run the AI audit report (Try it, step 6). Expected: the model calls from steps 3–5 as AI action records, and "No unaudited CareConnect model calls".
3. Talking point: an IAM condition makes AWS refuse any CareConnect model call without the PHI guardrail. Genesys-hosted AI (the AVA) uses Genesys guardrails and the AI Control Plane.

## Step 7: Event-driven follow-up (modules 02, 10)

1. The wrap-up needs a conversation an agent handles. In a new chat, say "I need to refill my prescription", verify as Maya, then ask the assistant for a person. The `patient_asked` handoff routes the chat to **CareConnect Patient Services**.
2. Answer it as the agent, end it and pick the wrap-up code **Refill requested**.
3. Expected: a workitem "Confirm the refill reached the pharmacy" in the CareConnect follow-up workbin, due in 24 hours. With `demo_delay_minutes: 2`, the reminder appears on module 10's inbox page about two minutes later.
4. Talking point: Genesys Cloud pushes the wrap-up event to Amazon EventBridge. Send the same event twice and only one workitem is created.

## Step 8: Insights (module 11)

1. Invoke module 11's ingest function for the last hour (its Deploy section shows the command).
2. In Athena, workgroup `careconnect-<deployment>-11`, run the saved query "CareConnect ava containment". Expected: the step 2 refill counts as contained under `prescription_refill`.
3. Run "CareConnect escalation reasons". Expected: the step 4 chest-tightness chat under `red_flag`, routed to `nurse_line`.
4. Talking point: only IDs, categories, counts and times land in your data lake; no transcript text or patient fields.

## Swap the story (E3)

1. Optional, if you have a second deployment running the `careconnect-labs` pack (your own deployment name; see RUNBOOK.md section 10). Open that deployment's module 01 test page and run step 2 of [the labs demo script](../careconnect-labs/demo-script.md): Maya asks whether her lab results are back, and the assistant gives their status only and offers a clinician callback.
2. Talking point: both deployments run the same module code. Only the scenario pack (`scenario.pack` in the parameters file) differs, and `scripts/check_scenario_swap.py` proves in CI that swapping it needs no change outside `journey/`.

## What this demo isn't

CareConnect isn't HIPAA compliant as delivered. Using real patient data needs BAAs with AWS and Genesys, HIPAA-eligible services and your own compliance review.
