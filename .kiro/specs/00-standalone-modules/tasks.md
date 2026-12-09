# Tasks: 00-standalone-modules

In this order: accuracy fixes, then option A in the migration order of `investigation.md` Section 6, then the other doors. Every task leaves `uv run scripts/check_all.py` passing.

## Accuracy fixes (Requirement 1)

- [x] 1. Secret scan baseline: review the 18 Synthea findings in `journey/careconnect-labs/data/fhir` (failing at base `124ecf2`) and accept them as false positives (design 1.5).
- [x] 2. `check_manifests.py`: detect every cross-module read pattern; require fallbacks for optional dependencies and preconditions for required ones; fix the manifests the new rules flag (design 2.1, 2.2).
- [x] 3. Override variables in 03, 05, 07, 09 and 11; 11 moves to the `governance_path` pattern; 09 marks 12 optional; precondition messages name the variables; `terraform.tfvars.example` and READMEs updated (design 1.1, 1.2).
- [x] 4. Participant-data keys documented in `modules/README.md` Section 13; root README dependency paragraph corrected (design 1.2).
- [x] 5. R1: the packs differ in steps 1, 2 and 6 (labs README, journey README, root README) (design 1.3).
- [x] 6. R2: the reset and the harness self-cleanup refuse a non-DynamoDB backend; tests; documented (design 1.4).

## Option A, "Try one pattern" (Requirements 2 to 6, 8)

- [x] 7. Contract: `participant_data` and `try` in `module.schema.json`; `participant_data.schema.json`; `check_manifests` rules (checked when present); `check_readmes` "Try it on its own" and Explore lines (checked when present); README template; `modules/README.md` Sections 2, 4, 6, 8, 11 (design 2.3, 2.4, 3, 6).
- [x] 8. Foundation: 12 and 08 framing, drivers and README sections (migration step 1).
- [x] 9. 01 and 04: drivers, README sections (step 2).
- [x] 10. 11: driver (step 3).
- [x] 11. 06: AWS-only mode (`transcription.genesys_events`), driver that pre-marks its own conversation (D8) (step 4).
- [x] 12. 07: driver on 06's table and bus; try set F + 06 (AWS-only) + 07 (step 5).
- [x] 13. 02: stand-in wrap-up codes and queue; ACW replay driver (step 6).
- [x] 14. 05: stand-in triage queue; two-tier driver (step 7).
- [x] 15. 09: optional 01, 06, 07 with stand-ins; callback and sample-feed driver (step 8).
- [x] 16. 10: journey-only README section and `try` block (step 9, D7).
- [x] 17. 03: guest-session driver; try set F + 01 + 03 (step 10).
- [x] 18. `scripts/try.py` with tests; RUNBOOK "Try one module"; E1 Run A (step 11). (The RUNBOOK section and E1 Run A are written with task 21.)

## The other doors (Requirements 9 to 12)

- [x] 19. `scripts/preflight.py` with tests (read-only).
- [x] 20. `scripts/demo_mode.py` with tests.
- [x] 21. `AGENTS.md`; root README by the four doors with the option A dependency map; RUNBOOK preflight and demo mode.
- [x] 22. Turn on `REQUIRE_TRY` and `REQUIRE_DOORS`; `check_all.py` passes all 16 checks including copy-out.

## Live verification (Requirement 13, after the merge to `main`)

Before tasks 23 to 26, agree with the maintainers what a coding agent may approve on their behalf, and what still needs a person (anything that destroys, deletes or replaces `demo` or `labs` resources, deleting loaded patient records, the hands-on module 09 callback and E12 call).

- [ ] 23. Plan every changed module on `demo` (main checkout) and `labs` (`.worktrees/deploy-labs`) and show the plans to a maintainer before any apply (Requirement 13.3): no stand-ins (09's widget keeps `communicationTypeFilter = "call"`), no replacements, and 06's `moved` blocks plan only address moves plus the new `analyzer_function_name` parameter; tell a maintainer before re-applying 06 or 07 on `demo`.
- [ ] 24. Re-apply; `demo` passes E7, E8, E10 (both suites), E11, E9, E14, the governance scan and E5 steps 1, 3 and 8; `labs` passes E7, E8 and E10.
- [ ] 25. Show each driver working live, using option C (decided 20 Nov 2026). The drivers for 01, 03, 04, 05 (tier 1), 07, 08, 11 and 12 run on `labs`. A third deployment `try` (its own worktree and secret, no phone number, "(try)" names) holds the foundation plus 06 (AWS-only), 02, 05 (its own queue) and 09, one at a time. Each is destroyed after its proof after a person confirms, and `try` is torn down at the end. Settle on `try` before calling 09's lesson done: the panel opens next to the driver's callback on the stand-in queue (`call,callback`); if it doesn't, report it with the options (another media type for the driver, or the feed-only proof). Settle on `labs` for 03: `scripts/try.py 03-agentic-self-service --plan` reports 08's write actions correctly, and the driver finds the conversation by module 01's flow.
- [ ] 26. Results report with per-item status and remaining maintainer actions.
