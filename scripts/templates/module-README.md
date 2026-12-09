# NN · Module title

> Part of [CareConnect](../../README.md), a Genesys Cloud + AWS healthcare blueprint library. Demo only: synthetic data, not production ready, not HIPAA compliant as delivered.

## What this demonstrates

**The pattern in one bold sentence.** Then two or three sentences on what the module does and why a builder would use it.

Patterns worth copying, even if you don't use the rest:

- **…**
- **…**

**Where Genesys meets AWS:** [`infra/main.tf`](infra/main.tf#L1-L3), one sentence on what crosses there. The linked lines hold the code comment "This is where Genesys Cloud and AWS meet".

**See it run:** A recording isn't available yet. To see it work now, use "Try it on its own" below. (Replace with a link to a recording or a captured example with synthetic data only)

## Where it fits in the journey

Which CareConnect journey step(s) this module serves, what the patient experiences, and which other modules it works with.

## Architecture

Diagram source: [`architecture.mmd`](architecture.mmd).

```mermaid
flowchart LR
  A["Genesys Cloud"] -->|"1"| B["AWS"]
```

1. … Mark the step where Genesys Cloud and AWS meet with **This is where Genesys Cloud and AWS meet.**
2. …

Contracts: [`schemas/`](schemas/) (if the module defines payloads).

## Prerequisites

**Genesys Cloud org:** features, integrations and OAuth client permissions this module needs.

**AWS account:** services and permissions to create them; Region notes.

**Local tools:** Terraform ≥ 1.9, AWS CLI v2, Python 3.12 (via uv).

**Other modules:** deployed outputs this module reads (and the variables that replace them), or "None".

## Deploy

Keep this folder (and its `terraform.tfstate`) until you've run teardown.

**From the CareConnect repo**, with a parameters file:

```bash
uv run scripts/params.py to-tfvars params/<deployment>.yaml --module NN-name
source scripts/genesys_env.sh careconnect/<deployment>/genesys-oauth <genesys-region>
terraform -chdir=modules/NN-name/infra init
terraform -chdir=modules/NN-name/infra apply
```

**From a copy of this folder:**

```bash
cp infra/terraform.tfvars.example infra/terraform.tfvars   # then edit it
export GENESYSCLOUD_OAUTHCLIENT_ID=... GENESYSCLOUD_OAUTHCLIENT_SECRET=... GENESYSCLOUD_REGION=...
terraform -chdir=infra init
terraform -chdir=infra apply
```

How long apply takes, and anything to do after it (for example, loading data).

## Try it

1. Manual steps, with what you should see after each.
2. …

Automated version: `tests/sandbox/test_<step>.py` (see its docstring for the environment variables).

## Try it on its own

**Try set:** the foundation (12 and 08) plus this module, and any `try.also_deploy` modules from `module.yaml`.

Deploy the try set (it skips modules already deployed and asks before each apply):

```bash
uv run scripts/try.py NN-name --params params/<deployment>.yaml
```

Send sample input (synthetic, from `schemas/examples` and the module's own fixtures), from this folder:

```bash
PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \
  python -m <pkg>.try_it --deployment <deployment> --region <aws-region>
```

What it prints (IDs, outcomes and counts only), and what you should see in Genesys Cloud or AWS.

**Billable while deployed:** what this try set costs while it's up.

**Participant data it reads:** the `careconnect.*` keys (modules/README.md Section 13) your own flows must set, or "None".

Any exception where the Genesys Cloud channel is the lesson, and what the driver can't stand in for.

## Adapt it to your use case

What to change for a different use case or industry, and where. Story values are configuration (in the CareConnect repo, the scenario pack under `journey/`), not code.

## Teardown

```bash
terraform -chdir=infra destroy
```

What this removes, the order relative to other modules (reverse of `depends_on`), and anything to clean up first. Then confirm nothing is left:

```bash
uv run scripts/release/teardown_scan.py --deployment <deployment> --module NN-name
```

## Cost

Idle cost per month (name each fixed-cost item, for example a KMS key), and per-demo cost.

## Capability status

Which capabilities are GA, which have an adapter, and which path is active.

**Demo-only shortcuts:** each shortcut, and what to do instead in production.

## Optional connectors

Third-party connectors this module supports (off by default), or "None".

## Related Genesys blueprints

Links to Genesys blueprints and documentation that go deeper on this pattern.

<!-- Module-specific sections (for example "Rotating the API key") go here, after the required ones. -->
