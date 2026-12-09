"""Try module 12 on its own: check the Genesys Cloud secret, then make one governed model call.

Run from the module folder (or a copy of it) after `terraform apply`:

    PYTHONPATH=src:lib uv run --no-project --python 3.12 --with-requirements tests/requirements.txt \\
        python -m governance.try_it --deployment <d> --region <aws-region>

1. DescribeSecret on the Genesys Cloud OAuth secret: is a value stored yet
   (set_secret)? The value is never read.
2. One call through the governed helper (careconnect_lib.bedrock) with a
   synthetic prompt written for this driver. It holds a made-up phone number,
   so the PHI guardrail should mask it before the model sees it.

Settings come from module 12's SSM outputs (/careconnect/<d>/12-governance/).
Prints IDs, outcomes and counts only: never the prompt, the reply or the secret.
Your AWS identity needs secretsmanager:DescribeSecret, ssm:GetParametersByPath,
Bedrock model access, and logs:CreateLogStream / PutLogEvents on the AI audit log group.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Callable, Optional

from careconnect_lib.bedrock import GovernedModel

MODULE = "12-governance"
NEEDED = ("genesys_secret_arn", "guardrail_id", "guardrail_version", "ai_audit_log_group", "ai_model_id")
PURPOSE = "try_it_sample"
# Synthetic, written for this driver: a made-up caller and a phone number in the
# 555-01xx range reserved for fiction. No real person, no patient record.
SAMPLE_PROMPT = ("Repeat this message back in one sentence: please call me back at 555-010-0142 "
                 "to move my appointment to a later time.")


def outputs(session: Any, deployment: str, module: str) -> dict[str, str]:
    """The module's published SSM outputs, keyed by the last path segment."""
    ssm = session.client("ssm")
    prefix = f"/careconnect/{deployment}/{module}"
    values: dict[str, str] = {}
    kwargs: dict[str, Any] = {"Path": prefix, "Recursive": False}
    while True:
        page = ssm.get_parameters_by_path(**kwargs)
        for parameter in page.get("Parameters", []):
            values[parameter["Name"].rsplit("/", 1)[-1]] = parameter["Value"]
        if not page.get("NextToken"):
            return values
        kwargs["NextToken"] = page["NextToken"]


def secret_has_value(session: Any, secret_arn: str) -> bool:
    """DescribeSecret only: True when a current version exists. Never reads the value."""
    described = session.client("secretsmanager").describe_secret(SecretId=secret_arn)
    return any("AWSCURRENT" in stages for stages in (described.get("VersionIdsToStages") or {}).values())


def run(args: argparse.Namespace, session: Any = None, out: Callable[[str], None] = print) -> int:
    if session is None:
        import boto3

        session = boto3.session.Session(region_name=args.region)
    found = outputs(session, args.deployment, MODULE)
    missing = [k for k in NEEDED if not found.get(k)]
    if missing:
        out(f"module 12 isn't deployed for {args.deployment} (missing outputs: {', '.join(missing)}): "
            f"run scripts/try.py {MODULE}")
        return 2

    stored = secret_has_value(session, found["genesys_secret_arn"])
    out(f"Genesys Cloud secret: {'value stored' if stored else 'no value yet (run governance.set_secret)'}")

    model = GovernedModel(model_id=found["ai_model_id"], guardrail_id=found["guardrail_id"],
                          guardrail_version=found["guardrail_version"], audit_log_group=found["ai_audit_log_group"],
                          module=MODULE, deployment=args.deployment,
                          client=session.client("bedrock-runtime"), logs_client=session.client("logs"))
    result = model.converse(purpose=PURPOSE, messages=[{"role": "user", "text": SAMPLE_PROMPT}],
                            max_tokens=100, temperature=0)
    out(f"guardrail: {result.guardrail} (masked = the phone number was replaced before the model saw it)")
    out(f"outcome: {result.outcome}; reply length: {len(result.text)} characters (AI-generated, not shown)")
    out(f"AI action record: {result.record_id} in {found['ai_audit_log_group']}")
    return 0 if stored else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True, help="deployment name (the <d> in /careconnect/<d>/...)")
    parser.add_argument("--region", required=True, help="AWS Region the module is deployed in")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
