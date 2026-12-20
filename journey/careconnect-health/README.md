# Scenario pack: CareConnect Health

| Path | Contents |
|---|---|
| `pack.yaml` | Pack name, version and the steps it covers |
| `organization.yaml` | Health system, demo persona, duplicate-match patient, queues |
| `steps/` | Story values per journey step (verification, intents, routing, follow-up tasks, reminders). `3-multi-agent.yaml` also holds the optional `investigation` block (criteria, reviewer role, review time limit, fixed patient wording, AVA wording) and `6-governed-ai.yaml` the `evidence_excluded_topics` list; both are used only when module 04's evidence investigation is on |
| `prompts/` | Prompts for agent assist and triage |
| `rules/` | Red flags and triage rules. Payer rules are in `steps/3-multi-agent.yaml` |
| `knowledge-base/` | Knowledge base documents for agent assist |
| `evals/` | Eval sets (E5 step 3 and step 8, E7–E11) the release harnesses run, and `e-investigation-gold.yaml`, the 17-case gold set for module 04's optional investigation (run with `scripts/release/e_investigation.py --only gold`) |
| `demo-script.md` | What to do and say, steps 1–8 |
| `data/` | 20 synthetic FHIR patients and how they were generated, and `documents/`, the synthetic documents and hand-written labels for module 04's optional investigation (load with `scripts/load_documents.py`) |

To tell a different story, copy this folder, change the content and set `scenario.pack` in your parameters file. Module code stays the same.
