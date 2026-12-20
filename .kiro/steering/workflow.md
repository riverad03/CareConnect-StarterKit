---
inclusion: always
---
# Long-running actions

Maintainer preference (December 2026): don't make the maintainer watch the screen for status.

- Run any action that takes more than a few minutes as a workflow with step notifications, not as a background script that the chat polls. This covers deploys (`terraform apply`), smoke tests, gold-set and eval runs, and chains of these.
- Give each workflow ordered steps (for example deploy, then test, then report). Each step reports when it starts, finishes or stops, and the last step writes a short summary of the results.
- Keep the safety stops inside the workflow. A plan that destroys or replaces anything is not applied: the step pauses and asks the maintainer, showing what would be removed. The rules in `AGENTS.md` ("Safety rules") still apply.
- Answer a status question from the workflow's state, never by blocking the chat until something finishes.
- Short checks (unit tests, `check_all.py`, a single plan) can run directly.
- Before asking the maintainer to do a live step (a rehearsal, a sign-in, a test chat), clear the noise from earlier tests
  first: workitems left in the sandbox's review queue or held on the maintainer's user by earlier test runs and rehearsals.
  End any assignment, then delete them; this standing approval covers only those test leftovers (maintainer, December
  2026). Report what was cleared (counts and short IDs) in the same message as the request. Never decide a non-eval review.
