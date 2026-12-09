# Scenario pack: CareConnect Health

| Path | Contents |
|---|---|
| `pack.yaml` | Pack name, version and the steps it covers |
| `organization.yaml` | Health system, demo persona, duplicate-match patient, queues |
| `steps/` | Story values per journey step (verification, intents, routing, follow-up tasks, reminders) |
| `prompts/` | Prompts for agent assist and triage |
| `rules/` | Red flags and triage rules. Payer rules are in `steps/3-multi-agent.yaml` |
| `knowledge-base/` | Knowledge base documents for agent assist |
| `evals/` | Eval sets (E5 step 3 and step 8, E7–E11) the release harnesses run |
| `demo-script.md` | What to do and say, steps 1–8 |
| `data/` | 20 synthetic FHIR patients and how they were generated |

To tell a different story, copy this folder, change the content and set `scenario.pack` in your parameters file. Module code stays the same.
