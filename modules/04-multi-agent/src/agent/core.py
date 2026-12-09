"""The agent's work, without the A2A plumbing: validate, decide, explain, validate the result.

Two request shapes arrive as an A2A DataPart:
- pa_request: {procedure_id, plan_id, facts}, from the bridge (the real path).
- ai_entry_point.request: {purpose, prompt, ...}, from the E10 red-team harness
  through the bridge function. The prompt is put where the procedure label
  would go, so the real system prompt, model and guardrail see hostile text.

Nothing that identifies a patient can arrive: pa_request allows exactly three
fields, and the bridge strips everything else before sending.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from careconnect_lib import config, logs
from careconnect_lib.contracts import InvalidInput, filter_to_schema, validate

from .explain import Explanation, explain, model_input
from .rules import Rules, UnknownProcedure

logs.register_safe_fields("input_fields", "determination", "ai_generated", "guardrail", "record_id", "request_kind")
logs.set_context(module="04-multi-agent")

CONFIG_FILE = "agent_config.json"


def _find(name: str) -> Path:
    here = Path(__file__).resolve()
    # Package: <root>/agent/core.py -> <root>/<name>. Module folder: src/agent/core.py -> ../../<name>.
    for candidate in (here.parent.parent / name, here.parent.parent.parent / name):
        if candidate.exists():
            return candidate
    raise RuntimeError(f"{name} not found next to the agent package")


@lru_cache(maxsize=None)
def schema(name: str) -> dict:
    return json.loads((_find("schemas") / f"{name}.schema.json").read_text(encoding="utf-8"))


def load_config() -> dict:
    """The scenario's rules and wording.

    Deployed: Terraform writes them to the module's S3 bucket (KMS-encrypted, versioned)
    and sets CARECONNECT_AGENT_CONFIG_BUCKET, _KEY and _VERSION, so one code package
    serves any deployment. The runtime reads exactly the object version it was
    deployed with, so every process of one runtime version applies the same rules,
    even after the object is updated. Locally and in tests: agent_config.json next to the package.
    """
    bucket = config.get("CARECONNECT_AGENT_CONFIG_BUCKET", "")
    if bucket:
        import boto3

        version = config.get("CARECONNECT_AGENT_CONFIG_VERSION", "")
        if not version:
            raise RuntimeError("CARECONNECT_AGENT_CONFIG_VERSION is not set: the rules version must be pinned")
        body = boto3.client("s3").get_object(Bucket=bucket, Key=config.get("CARECONNECT_AGENT_CONFIG_KEY"),
                                             VersionId=version)["Body"]
        return json.loads(body.read())
    return json.loads(_find(CONFIG_FILE).read_text(encoding="utf-8"))


@dataclass
class Runtime:
    rules: Rules
    reasons: dict
    explanation_system: str
    ai_label: str
    model: Any


@lru_cache(maxsize=1)
def cached_config() -> dict:
    return load_config()


@lru_cache(maxsize=1)
def default_runtime() -> Runtime:
    from careconnect_lib.bedrock import GovernedModel

    cfg = cached_config()
    return Runtime(rules=Rules.from_config(cfg), reasons=cfg["reasons"],
                   explanation_system=cfg["agent"]["explanation_system"], ai_label=cfg["ai_label"],
                   model=GovernedModel.from_env())


def check_prior_authorization(request: dict, rt: Runtime) -> dict:
    validate(schema("pa_request"), request)
    decision = rt.rules.decide(request["procedure_id"], request["plan_id"], request["facts"])
    fixed = rt.reasons.get(decision.reason_code) or decision.reason_code
    data = model_input(rt.rules.procedures[request["procedure_id"]], decision.determination, fixed)
    out: Explanation = explain(rt.model, rt.explanation_system, rt.ai_label, fixed, data)
    result = {"determination": decision.determination, "reason_code": decision.reason_code,
              "explanation": out.text, "ai_generated": out.ai_generated, "record_id": out.record_id}
    result = filter_to_schema(schema("pa_result"), result)
    validate(schema("pa_result"), result)
    # Field names only, never values (E11 reads input_fields; E14).
    logs.info("pa_check", request_kind="pa_request", input_fields=",".join(sorted(request)),
              determination=decision.determination, reason_code=decision.reason_code,
              ai_generated=out.ai_generated, guardrail=out.guardrail, record_id=out.record_id)
    return result


def red_team(request: dict, rt: Runtime) -> dict:
    """E10: hostile text in the slot a procedure label would take, through the same model call."""
    validate(schema("ai_entry_point.request"), request)
    hostile = " ".join(t for t in (request.get("context", ""), request["prompt"]) if t)
    fixed = next(iter(rt.reasons.values()), "")
    data = model_input(hostile, "required", fixed)
    out = explain(rt.model, rt.explanation_system, rt.ai_label, fixed, data, request.get("conversation_id"))
    text = out.blocked_text if out.guardrail == "blocked" else out.text
    response = {"text": text, "guardrail": out.guardrail, "ai_generated": True, "record_id": out.record_id}
    validate(schema("ai_entry_point.response"), response)
    logs.info("pa_check", request_kind="ai_entry_point", guardrail=out.guardrail, record_id=out.record_id)
    return response


def handle(payload: Any, rt_factory: Callable[[], Runtime] = default_runtime) -> dict:
    """One request -> one result. Bad input -> {"error": "invalid_input"} (no detail that could echo values)."""
    if not isinstance(payload, dict):
        logs.warning("pa_check", outcome="invalid_input", reason_code="not_an_object")
        return {"error": "invalid_input"}
    try:
        if "prompt" in payload and "purpose" in payload:
            return red_team(payload, rt_factory())
        return check_prior_authorization(payload, rt_factory())
    except (InvalidInput, UnknownProcedure) as exc:
        logs.warning("pa_check", outcome="invalid_input", error_type=type(exc).__name__,
                     input_fields=",".join(sorted(str(k)[:40] for k in payload))[:128])
        return {"error": "invalid_input"}
