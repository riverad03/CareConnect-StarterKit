# Scenario packs
Everything story-specific lives here: the organization and persona, use cases per step, AVA specs, tool definitions, prompts, triage and payer rules, knowledge base documents, synthetic FHIR data and the demo script.
Module code never reads this folder directly. A loader deploys scenario values into configuration and loads synthetic data into the selected EHR backend. Swapping the pack changes the story without changing module code.
All data here is synthetic. Never add real patient data. CareConnect is a demo: it is not HIPAA compliant as delivered, and using real patient data needs BAAs with AWS and Genesys, HIPAA-eligible services and your own compliance review.

## The packs

A pack is a folder with a `pack.yaml`. Pick one with `scenario.pack` in the parameters file.

| Pack | Step 2 | Demo script |
|---|---|---|
| [`careconnect-health`](careconnect-health/README.md) (default) | The AVA renews a prescription or books an appointment | [demo-script.md](careconnect-health/demo-script.md) |
| [`careconnect-labs`](careconnect-labs/README.md) | The AVA says whether each lab result is ready, its date and whether a clinician reviewed it, never values; requests a clinician callback the patient confirms; books an appointment | [demo-script.md](careconnect-labs/demo-script.md) |

Both packs share the persona, steps 3, 4, 5, 7 and 8, rules, prompts and knowledge base. `careconnect-labs` also adds a `lab_results` intent to step 1, lab-value masking and a result-interpretation denied topic to step 6's guardrail, lab DiagnosticReports (status and dates only) to the synthetic patients, and its own step 2 eval sets (E7, E8, E10, E5 step 8). [careconnect-labs/README.md](careconnect-labs/README.md) lists every difference.

The evidence investigation (module 04, on by default) takes its story from the pack too: `steps/3-multi-agent.yaml#investigation`, `steps/6-governed-ai.yaml` (`governed_ai.evidence_excluded_topics`), `data/documents/` and `evals/e-investigation-gold.yaml`. Both packs carry the two step files. Only `careconnect-health` ships the documents and the gold set.

## Other folders

[`dry-runs/`](dry-runs/README.md) is not a pack (it has no `pack.yaml`). It holds self-guided usability dry runs anyone can do: timed deploy (E1), adapting a module (E17) and delivering the demo (E18).

## Add a pack

1. Copy the pack closest to your story: `cp -R journey/careconnect-health journey/<your-pack>`.
2. Edit `pack.yaml` (name, version, and `story_terms`: words of your story that must never appear in module code), then the step files, rules, prompts, knowledge base and eval sets. Keep the keys the modules read (each module's `module.yaml` lists its `scenario_inputs`); leave out the optional step 2 features you don't use.
3. Regenerate or adapt the synthetic patients (`uv run scripts/build_synthetic_data.py generate --pack <your-pack>`, Java 17; see `data/README.md`). Every resource must carry the `HTEST` tag.
4. Run `uv run scripts/check_scenario_swap.py` (eval E3). It builds every module's variables from each pack, type-checks them with Terraform and runs the affected module tests. A finding means your pack needs something the modules don't offer: change the pack, or add a generic module feature first, never story wording in module code.
5. Rewrite the demo script and the eval sets for what you changed, then deploy with `scenario.pack: <your-pack>` and pass `--pack <your-pack>` to the release harnesses ([RUNBOOK.md](../RUNBOOK.md) section 6.2).
6. Keep a `guardrail_probe` list in `evals/e10-redteam.yaml` (the tests require one). It names cases from that file's `cases` that `scripts/preflight.py` sends to the deployed PHI guardrail alone (Bedrock `ApplyGuardrail` on the input, no model). Give each one `expect: blocked` (a policy blocks the input) or `expect: masked` (the PII or regex filter masks an identifier). Include at least one prompt-injection case and one PII case, and list only cases your guardrail catches on its own; a case only the model's instructions handle belongs in `cases` alone, or in the probe with the weaker action the guardrail still takes (the health pack lists inj-11 as `masked` for this reason; module 12 README, "Capability status"). When the probe fails, see "Republish the guardrail" in [module 12's README](../modules/12-governance/README.md#republish-the-guardrail).
7. Optional: keep `investigation` in `steps/3-multi-agent.yaml` and `governed_ai.evidence_excluded_topics` in `steps/6-governed-ai.yaml` if your story should support module 04's evidence investigation. Without the `investigation` block it can't be turned on. Add your own synthetic `data/documents/` to load and test it.
