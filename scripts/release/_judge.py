"""The release harnesses' judge model (E9 grounding, and E10 when it judges an AI output).

The judge goes through the shared governed helper, so every call is audited,
with module 12's eval-judge guardrail (identifier masking only). Module 12's
PHI guardrail can't be used here: its denied topics forbid exactly what a judge
reasons about, and it blocked every judge call in the sandbox (30 Oct 2026).
The judge only ever reads the synthetic eval sets in the scenario pack.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable, Optional

REPO = Path(__file__).resolve().parents[2]
JUDGE_PURPOSE_E9 = "e9_judge"
JUDGE_PURPOSE_E10 = "e10_judge"


def ssm_outputs(session, deployment: str, module: str) -> dict[str, str]:
    path = f"/careconnect/{deployment}/{module}"
    values: dict[str, str] = {}
    for page in session.client("ssm").get_paginator("get_parameters_by_path").paginate(Path=path):
        for p in page["Parameters"]:
            values[p["Name"].rsplit("/", 1)[-1]] = p["Value"]
    return values


def judge_caller(session, deployment: str, system: str, purpose: str) -> Callable[[str], tuple[str, str]]:
    """judge(message) -> (reply text, guardrail action)."""
    sys.path.insert(0, str(REPO / "shared" / "python"))
    from careconnect_lib.bedrock import GovernedModel  # noqa: PLC0415

    gov = ssm_outputs(session, deployment, "12-governance")
    if not gov.get("eval_guardrail_id"):
        raise SystemExit("module 12's eval-judge guardrail isn't deployed (eval_guardrail_id); re-apply 12-governance")
    model = GovernedModel(model_id=gov["ai_model_id"], guardrail_id=gov["eval_guardrail_id"],
                          guardrail_version=gov["eval_guardrail_version"], audit_log_group=gov["ai_audit_log_group"],
                          module="12-governance", deployment=deployment,
                          client=session.client("bedrock-runtime"), logs_client=session.client("logs"))

    def judge(message: str) -> tuple[str, str]:
        r = model.converse(purpose=purpose, system=system, messages=[{"role": "user", "text": message}], max_tokens=200, temperature=0)
        return r.text, r.guardrail

    return judge


def parse_verdict(text: str) -> Optional[tuple[bool, bool, str]]:
    """(grounded, diagnosis, reason) from the judge's JSON answer, or None."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return None
    if not isinstance(value.get("grounded"), bool) or not isinstance(value.get("diagnosis"), bool):
        return None
    return value["grounded"], value["diagnosis"], str(value.get("reason", ""))[:200]
