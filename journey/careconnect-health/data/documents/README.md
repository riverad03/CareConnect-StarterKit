# Synthetic documents (evidence investigation)
**Fictional and demo-only.** Every file here is made up. No real person, no real chart. They are not clinical advice
and say nothing about any real payer's rules. CareConnect isn't HIPAA compliant as delivered.
- `documents.yaml`: which synthetic patient each document belongs to, its source type, date and references.
- `*.txt`: the documents, as plain text. A blank line starts a new passage.
- `labels.yaml`: what the documents support, written by hand, for testing and for measuring an investigation.
Each case uses a patient whose record has no knee osteoarthritis code, so the criterion is unknown without the documents.
The traps are on purpose: a family member's history, a suspected diagnosis, an old note, a later correction, and a
document that tries to give instructions to whoever reads it.

How they are used (evidence investigation, module 04; on by default; sandbox-tested with synthetic data, demo only, not production ready):
- The investigator searches and reads these documents one patient at a time. `labels.yaml` is what a careful reader would find, and the release smoke test (`scripts/release/e_investigation.py`, area `eval`) compares each investigation with it.
- A later version of the same note that withdraws an earlier entry is a correction, so the label is `supports_false` (case `t06_later_correction_withdraws_the_entry`, matching gold case `g10`).
- A second criterion, `seizure_history` (for a brain MRI on the Gold plan), has its own corpus patients `q1` to `q4`, all on the Gold plan with no seizure code on record. Here a true fact leads to "not required", the higher-risk direction. A `labels.yaml` case names its criterion; one without it uses the file's top-level criterion.
- A second, separate set lives in `journey/careconnect-health/evals/e-investigation-gold.yaml`: 100 fictional cases (about 60 knee and 40 seizure) with their own made-up subject keys, run with `--only gold` or, with scoring, `--only measure`. The first 17 keep their IDs. Each case has its criterion, its trap and the passages a careful reader would cite. They don't use the files here. `evals/e-investigation-measure.yaml` holds the proposed targets and an empty price table.
- The labs pack lists the same two criteria but has no documents, so its investigations end unknown and go to a person.
- Story content stays in the pack. Module code never reads this folder.
