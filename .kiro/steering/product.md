---
inclusion: always
---

# CareConnect product intent

The source of truth is `BUSINESS_INTENT.md` at the repo root. This file summarizes the rules that apply to every task. When something isn't covered here, read the relevant section of `BUSINESS_INTENT.md` (it is not inlined here, to keep context small). If it still isn't answered, stop and ask the maintainers (open an issue). Don't guess.

Conflict order: Principles (Section 4), then Goals (Section 2), then Build approach (Section 6).

## What CareConnect is

An open-source healthcare demo and blueprint library for Genesys Cloud and AWS. It is two things at once:

- One 8-step patient journey ("CareConnect Health") that shows Genesys + AWS working together.
- 12 independent integration modules. Each teaches one Genesys ↔ AWS pattern, is published as a standalone Genesys blueprint, and can be copied into someone else's project.

Audience: anyone learning how Genesys Cloud and AWS work together, Genesys and AWS builders, solution consultants and architects, and contributors. They clone the repo, point it at their own Genesys org and AWS account, and explore a pattern, try one module, run the journey or take one module into their own project.

## Principles

1. Teach, don't impress. Prefer the obvious implementation. Comment the point where Genesys and AWS meet.
2. Every module stands alone. A module never imports code from outside its own folder. Shared helpers are vendored into the module's `lib/`. Depending on another module's deployed outputs is fine if declared in `module.yaml`.
3. Two accounts are enough. Everything required runs on a Genesys Cloud org and an AWS account. Third-party systems are optional connectors under `connectors/`, off by default.
4. Configuration, not code. The parameters file retargets the deployment; the scenario pack changes the story.
5. Real capabilities only. Use documented features. Non-GA capabilities sit behind an adapter interface and flag; v1 builds only the GA path. Label capability status.
6. Safe by default. Synthetic data, least privilege, encryption, governed model calls, no secrets in code.
7. Cheap and disposable. Low idle cost by default. Every module tears down cleanly.
8. Jumpstart, not turnkey. Show how; don't operationalize. Mark shortcuts as demo-only.
9. Ship in slices. Each module is published when it passes its gate.

## Story vs. code

- All story-specific content (use cases, prompts, AVA specs, tool definitions, triage and payer rules, knowledge base documents, synthetic data, demo script) lives in the scenario pack under `journey/`.
- Module code never contains use-case specifics such as "refill", "prior authorization" or the persona's name. Modules read scenario values from deployed configuration, never from `journey/` directly.
- Test: swapping the scenario pack must not require changes outside `journey/` (eval E3).

## Done means evals pass

A module is done only when its gate passes: E2 (copy-out independence), E6 (contracts), E13 (no hardcoded values), E14 (no patient data in logs), E15 (clean teardown), its step tests in E5, E10 for any AI entry point it adds, and E1/E19 for its README. E8, E10, E13 and E14 have zero tolerance.
