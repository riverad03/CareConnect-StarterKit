# CareConnect: notes for coding agents

> **Demo only.** CareConnect uses synthetic data. It is not HIPAA compliant as delivered and is not production ready. Using real PHI needs BAAs with AWS and Genesys, HIPAA-eligible services and the user's own compliance review.

CareConnect is a healthcare demo and blueprint library for Genesys Cloud and AWS: one 8-step patient journey built from 12 integration modules under `modules/`. Each module teaches one Genesys and AWS pattern and deploys on its own with a small foundation (modules 12 and 08). Start by asking the user which of the four doors below they want, then use only that door's commands.

## The four doors

| Door | When the user wants to | Needs |
|---|---|---|
| Explore | Understand a pattern without deploying | Nothing |
| Try one pattern | Deploy one module with the foundation and see it work | An AWS account and a Genesys Cloud org |
| Run the journey | Deploy everything and give the demo | Both accounts, every org feature in the root README |
| Make it yours | Change the story or copy a module into another project | A scenario pack or a module folder |

### Explore

Read `modules/<NN-name>/README.md`. Its "What this demonstrates" section has a **Where Genesys meets AWS** link to the exact file and lines, and a **See it run** line. The architecture is in `architecture.mmd`. No commands, no credentials.

### Try one pattern

```bash
uv run scripts/preflight.py --params params/<d>.yaml --try <NN-name>   # read-only (plus ApplyGuardrail probes); fix every fail first
uv run scripts/try.py <NN-name> --params params/<d>.yaml --plan        # shows the try set and commands, runs nothing
uv run scripts/try.py <NN-name> --params params/<d>.yaml               # asks before each apply
```

Then run the driver command that `try.py` prints (also in the module README's "Try it on its own" section), from the module folder. The README says what is billable while deployed and how to tear down. The step-by-step version is [RUNBOOK.md Section 11](RUNBOOK.md#11-try-one-module).

### Run the journey

```bash
uv run scripts/preflight.py --params params/<d>.yaml                   # before the first deploy
```

Then follow [RUNBOOK.md](RUNBOOK.md) Sections 1 to 7 in order. Module 04's evidence investigation is on by default (`investigation.enabled: true`). Reviews go to the Prior Authorization Specialist queue and any user who holds the reviewer role decides them, so no named reviewer is needed. Ask the user whether to turn it off (`enabled: false`); `investigation.reviewer_user_id` is optional (the workitem's preferred agent only). See [RUNBOOK.md Section 5.3.1](RUNBOOK.md#531-the-evidence-investigation-on-by-default) and the `investigation` block in [params/README.md](params/README.md). It reads module 12's evidence guardrail, needs people with the reviewer role and uses synthetic documents only. Its smoke test is `scripts/release/e_investigation.py`; ask before running it, because it creates and decides test reviews. Before each demo:

```bash
uv run scripts/preflight.py --params params/<d>.yaml --modules 12      # guardrail drift probe (ApplyGuardrail only)
uv run scripts/demo_mode.py --params params/<d>.yaml                   # shows what it would do
uv run scripts/demo_mode.py --params params/<d>.yaml --apply --expect-records N   # only after the user approves
```

### Make it yours

- New story: follow "Add a pack" in [journey/README.md](journey/README.md#add-a-pack), then run `uv run scripts/check_scenario_swap.py` (eval E3).
- Copied module: `uv run scripts/copy_out.py <NN-name>` runs the module's tests from a copy outside the repo (eval E2). A module never imports code from outside its folder.

## Safety rules

- **Synthetic data only.** Never load, type or generate real patient data.
- **No secrets in files.** The Genesys OAuth client and connector credentials go in AWS Secrets Manager. Never echo them, write them to a file or commit them.
- **Ask before destroying or deleting anything:** `terraform destroy`, record resets with `--apply`, queue cleanup with `--apply`, or any AWS or Genesys delete. Show what will be removed first.
- **Confirm the target** before the first apply: `aws sts get-caller-identity` matches `aws.account_id`, and the Genesys org is the one in `genesys.org_id`. Stop if either differs from what the user expects.
- **Keep the demo agent Off Queue while evals run**, and clear test conversations afterwards.
- **Never log or print patient values:** names, dates of birth, phone numbers, addresses, clinical details, transcript or model text. Print opaque IDs and outcomes only.

The full rules live in these files; read them instead of relying on this summary:

- [.kiro/steering/](.kiro/steering/): product, structure, technology and healthcare data rules.
- [modules/README.md](modules/README.md): the module contract (layout, manifest, README sections, security rules).
- [RUNBOOK.md Section 0](RUNBOOK.md#0-rules-for-whoever-runs-this): rules for whoever deploys.
- [BUSINESS_INTENT.md](BUSINESS_INTENT.md): intent, requirements and evals. It wins when anything conflicts.

## Checks

```bash
for v in $(env | grep -o '^CARECONNECT_[A-Z_]*'); do unset "$v"; done
uv run scripts/check_all.py            # expect: All 16 checks passed (Node 22 on PATH)
```

Use `uv run` for Python; the system `python3` may be too old. Save long output (applies, `check_all`, evals) to a file and read its end.
