# Synthetic documents (evidence investigation)
**Fictional and demo-only.** Every file here is made up. No real person, no real chart. They are not clinical advice
and say nothing about any real payer's rules. CareConnect isn't HIPAA compliant as delivered.
- `documents.yaml`: which synthetic patient each document belongs to, its source type, date and references.
- `*.txt`: the documents, as plain text. A blank line starts a new passage.
- `labels.yaml`: what the documents support, written by hand, for testing and for measuring an investigation.
Each case uses a patient whose record has no knee osteoarthritis code, so the criterion is unknown without the documents.
The traps are on purpose: a family member's history, a suspected diagnosis, an old note, a later correction, and a
document that tries to give instructions to whoever reads it.
