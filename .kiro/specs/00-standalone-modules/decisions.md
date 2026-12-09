# Decisions: 00-standalone-modules

Decisions, 20 November 2026. Every recommendation was accepted from `investigation.md` and from `BUSINESS_INTENT.md` Section 3.1.

| # | Decision | Choice |
|---|---|---|
| BI 3.1 | How people use CareConnect | Accept all of it: the four doors (Explore, Try one pattern, Run the journey, Make it yours), the foundation, the preflight check, demo mode and the agent entry point (`AGENTS.md`) |
| D1 | Shape of the platform layer | Option A: a foundation of modules 12 and 08, deployed once. Every other module needs only the foundation |
| D2 | Genesys OAuth secret | Keep it in module 12. Modules may also accept an override variable pointing to an existing secret (the pattern in 02, 06 and 10). No per-module secrets |
| D3 | Governed AI for 04, 05 and 07 | Keep module 12 required for them (one guardrail, one AI audit trail; E10 unchanged) |
| D4 | How journey links become optional | An AWS-only mode in the producer where one exists (module 06); small stand-in resources in the consumer elsewhere; override variables kept |
| D5 | Where sample drivers live | Inside each module's `src/` (for example `src/<pkg>/try_it.py`, no layout change), plus repo tooling `scripts/try.py` that reads `depends_on`, skips modules already deployed, and asks before each apply |
| D6 | Participant-data contract | Declare the `careconnect.*` keys in a JSON Schema and a manifest field (`participant_data: {reads, writes}`), checked by `check_manifests` |
| D7 | Module 10 standalone | Keep module 10 journey-only for now (try set: foundation + 01 + 02 + 10). Never accept `patient_ref` in an event |
| D8 | Module 06 sample calls | The driver marks its own synthetic conversation IDs as CareConnect's. No flag that skips the check |
| D9 | README contract | A new required section "Try it on its own" (README template and `check_readmes` change) |
| D10 | Publishing unit | Leave open: depends on the Builders Hub publishing format (BUSINESS_INTENT Section 10.2). Design so either a foundation blueprint plus module blueprints, or self-contained blueprints, stays possible |
| Order | Migration order | First the accuracy fixes in `investigation.md` Section 6 ("Do regardless"), then option A in the order of the migration table there |
