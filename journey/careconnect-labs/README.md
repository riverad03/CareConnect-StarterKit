# Scenario pack: CareConnect Labs

The second scenario pack. It tells the same CareConnect Health story as [`careconnect-health`](../careconnect-health/README.md) with a different step 2, and proves that swapping the pack changes the story without changing module code (eval E3). Set `scenario.pack: careconnect-labs` in a parameters file to deploy it.

**Demo only.** All people and records are synthetic (Synthea). CareConnect is not HIPAA compliant: using real patient data would need BAAs with AWS and Genesys, HIPAA-eligible services and your own compliance review.

## What differs from careconnect-health

| Path | Difference |
|---|---|
| `steps/2-self-service.yaml` | Rewritten. No prescription refills. The AVA tells a verified patient whether each recent lab result is ready, its date and whether a clinician reviewed it, and never gives values, ranges or what a result means. Only final laboratory results count as ready. It can request a clinician callback (a FHIR CommunicationRequest the patient confirms with a clear yes) and books appointments as before |
| `steps/1-front-door.yaml` | One added intent, `lab_results`, so a lab question reaches the AVA. Refill requests still have an intent; they now go to a person |
| `steps/6-governed-ai.yaml` | The PHI guardrail also masks lab values with a unit (a `LAB_VALUE` regex, for example mg/dL or mmol/L) and denies explaining what a result means or whether it's normal (a `ResultInterpretation` denied topic). Added after the labs E10 run |
| `data/` | The same 20 patients and resources, plus up to 4 laboratory DiagnosticReports per patient: status, test name, category and dates only, never values or narrative. Some are set to `preliminary` (not ready) and a synthetic reviewer marker shows which were reviewed. See [`data/README.md`](data/README.md) |
| `evals/` | E7 (54 cases), E8, E10 and E5 step 8 are rewritten for step 2. E9, E11 and E5 step 3 are unchanged |
| `demo-script.md` | Step 2 is rewritten; the other steps are the same |
| `organization.yaml` | Only the persona's story text |

Everything else is a copy of careconnect-health: steps 3, 4, 5, 7 and 8, rules, prompts and the knowledge base. That includes the optional `investigation` block in `steps/3-multi-agent.yaml` and `evidence_excluded_topics` in `steps/6-governed-ai.yaml`, so module 04's evidence investigation can be switched on with this pack. The pack ships no synthetic documents and no investigation gold set (`data/documents/` and `evals/e-investigation-gold.yaml` exist only in `careconnect-health`), so `scripts/load_documents.py` and `scripts/release/e_investigation.py` need the health pack's documents or ones you add.

## Capability status

Step 2 uses the same generally available capabilities as careconnect-health: Genesys Cloud AI Studio virtual agents (AVA) with data action tools, and module 08's EHR operations on the default DynamoDB backend. `list_diagnostic_reports` and `prepare_communication_request` are module 08 operations; they are configured from this pack and need no new Genesys or AWS feature. The AI-generated labels and the demo-only notes are the same as in careconnect-health.

## Contents

| Path | Contents |
|---|---|
| `pack.yaml` | Pack name, version, the steps it covers and its story terms |
| `organization.yaml` | Health system, demo persona, duplicate-match patient, queues |
| `steps/` | Story values per journey step |
| `prompts/` | Prompts for agent assist and triage |
| `rules/` | Red flags and triage rules. Payer rules are in `steps/3-multi-agent.yaml` |
| `knowledge-base/` | Knowledge base documents for agent assist |
| `evals/` | Eval sets (E5 step 3 and step 8, E7 to E11) the release harnesses run |
| `demo-script.md` | What to do and say, steps 1 to 8 |
| `data/` | 20 synthetic FHIR patients with lab report status, and how they were generated |
