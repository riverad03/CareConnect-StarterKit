---
inclusion: always
---

# CareConnect repository structure and module contract

```
careconnect/
├── BUSINESS_INTENT.md           # Source of truth for intent, requirements and evals
├── README.md                    # Journey overview, module map, dependency map, prerequisites
├── RUNBOOK.md                   # From-scratch deploy, verify and teardown, step by step
├── modules/NN-<name>/           # One per module (see the contract below)
├── shared/                      # Source of truth for vendored helpers
├── journey/                     # Scenario pack(s): everything story-specific
├── connectors/<name>/           # Optional third-party connectors, off by default
├── params/                      # Parameters schema and example file
├── scripts/                     # Repo tooling (checks, helper sync, data loaders)
└── .github/workflows/           # CI
```

## Module contract

The contract is written down in `modules/README.md` (Slice 2). Read it before creating or changing a module. In short: `README.md`, `module.yaml`, `architecture.mmd`, `infra/` and `tests/` are required; `src/`, `lib/` (generated) and `schemas/` when used; `flows/`, `web/` and `policy/` are the only other allowed folders. `uv run scripts/check_all.py` enforces what can be checked.

## Module numbering

01 front door · 02 event streaming · 03 agentic self-service · 04 multi-agent (A2A) · 05 orchestration · 06 transcription and sentiment · 07 agent assist · 08 EHR data · 09 embedded agent app · 10 proactive engagement · 11 Lakehouse analytics · 12 governance.

## Specs

One Kiro spec per module, named `<NN>-<name>` (for example `08-ehr-data`). Cross-cutting work uses `00-<name>` (for example `00-foundations`, `00-module-contract`). Requirements come from Section 5.2 of `BUSINESS_INTENT.md` in EARS form; tasks include the evals from Section 7 that apply.
