# GENERATED from shared/python/careconnect_lib/bedrock.py by scripts/sync_helpers.py.
# Do not edit this copy. Edit the source in shared/ and re-run the sync.
"""Governed Amazon Bedrock calls: every model call goes through the PHI guardrail and is audited.

This is the one way CareConnect modules call a model with patient context
(journey step 6). The helper makes the safe path the default:

- The PHI guardrail (module 12) checks every patient- or EHR-derived input and
  the whole output. Message text is sent as `guardContent` by default. Once a
  request has a `guardContent` block, Bedrock runs the input policies (PII
  masking, denied topics, word filters, prompt attack) on those blocks only, so
  the one way to leave text unchecked on input is to pass it as a `trusted`
  part. Use `trusted` only for pack-authored static text: instructions and
  knowledge base passages. Why: the prompt-attack filter read instruction-like
  procedure passages next to a transcript as an injection and blocked good
  requests; AWS recommends tagging only the user input for this filter. The
  system prompt is pack-authored, so it isn't checked on input either. Never
  put patient text, transcript lines or record fields in a `trusted` part.
- The guardrail masks identifiers before the model sees them ({NAME}, {PHONE},
  {DATE_OF_BIRTH}, ...) and blocks prompt attacks and denied topics. When it
  blocks, the reply is the guardrail's blocked message, not model text.
- Every call (ok, blocked or error) writes one AI action record to module 12's
  audit log group. Records hold IDs, settings and outcomes, never text. If the
  record can't be written, the call raises AuditWriteError and the model text
  is not returned: there is no unaudited AI output.
- The result says it's AI-generated, so callers label it (AI_LABEL).

IAM backs this up: CareConnect roles may call Bedrock models only with module
12's guardrail (condition key bedrock:GuardrailIdentifier, see modules/README.md).

Example:
    from careconnect_lib.bedrock import GovernedModel

    model = GovernedModel.from_env()
    result = model.converse(purpose="agent_assist_suggestion", system="You help nurses ...",
                            messages=[{"role": "user", "text": transcript_excerpt}],   # all checked
                            conversation_id=conversation_id)
    # Mixed input: the transcript is checked on input, the pack's passages are not.
    model.converse(purpose="agent_assist_suggestion", system="You help nurses ...",
                   messages=[{"role": "user", "parts": [{"guard": transcript_excerpt}, {"trusted": passages}]}])
    show(result.text, label=os.environ["CARECONNECT_AI_LABEL"])

Settings (environment variables, set by the module's Terraform from module 12's outputs):
    CARECONNECT_AI_MODEL_ID, CARECONNECT_GUARDRAIL_ID, CARECONNECT_GUARDRAIL_VERSION,
    CARECONNECT_AI_AUDIT_LOG_GROUP, CARECONNECT_MODULE, CARECONNECT_DEPLOYMENT
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from . import config, contracts, logs

logs.register_safe_fields("purpose", "guardrail", "record_id", "model_id")

# The published contract is modules/12-governance/schemas/ai_action.schema.json;
# a test keeps this copy identical.
AI_ACTION_SCHEMA: dict = {
    "title": "AI action record",
    "description": "One record per governed model call, written by the shared bedrock helper to module 12's AI audit log group. Holds IDs, settings and outcomes only: no field can carry prompt text, response text or patient data.",
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "record_id", "time", "deployment", "module", "purpose", "model_id", "guardrail_id", "guardrail_version", "guardrail", "outcome", "latency_ms"],
    "properties": {
        "schema_version": {"type": "string", "enum": ["1"]},
        "record_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
        "time": {"description": "UTC, ISO 8601.", "type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?Z$"},
        "deployment": {"type": "string", "pattern": "^[a-z][a-z0-9-]{1,19}$"},
        "module": {"description": "Calling module, for example 07-agent-assist.", "type": "string", "pattern": "^[0-9]{2}-[a-z][a-z0-9-]*$"},
        "purpose": {"description": "Why the model was called, as a fixed identifier (for example agent_assist_suggestion).", "type": "string", "pattern": "^[a-z][a-z0-9_]{1,63}$"},
        "model_id": {"type": "string", "pattern": "^[A-Za-z0-9.:/_-]{1,200}$"},
        "guardrail_id": {"type": "string", "pattern": "^[a-z0-9]{1,64}$"},
        "guardrail_version": {"type": "string", "pattern": "^[0-9]{1,8}$"},
        "guardrail": {"description": "What the guardrail did: none, masked identifiers, or blocked.", "type": "string", "enum": ["none", "masked", "blocked"]},
        "outcome": {"type": "string", "enum": ["ok", "blocked", "error"]},
        "error_type": {"description": "Exception class name when outcome is error. Never the message.", "type": ["string", "null"], "pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}$"},
        "latency_ms": {"type": "integer"},
        "input_tokens": {"type": ["integer", "null"]},
        "output_tokens": {"type": ["integer", "null"]},
        "bedrock_request_id": {"description": "Matches the requestID of the CloudTrail event.", "type": ["string", "null"], "pattern": "^[A-Za-z0-9-]{1,64}$"},
        "conversation_id": {"description": "Genesys Cloud conversation ID, when the call is about one.", "type": ["string", "null"], "pattern": "^[0-9a-f-]{36}$"},
        "patient_ref": {"description": "Opaque, session-scoped EHR reference, when the call is about a verified patient.", "type": ["string", "null"], "pattern": "^pr_[A-Za-z0-9_-]{32}$"},
    },
}


class AuditWriteError(RuntimeError):
    """The AI action record couldn't be written, so the result was withheld."""


@dataclass(frozen=True)
class GovernedResult:
    text: str              # model text, or the guardrail's blocked message
    guardrail: str         # "none" | "masked" | "blocked"
    outcome: str           # "ok" | "blocked"
    record_id: str
    ai_generated: bool = True


def guardrail_action(response: dict) -> str:
    """Read what the guardrail did from the trace. stopReason alone can't tell masking from blocking."""
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            action = node.get("action")
            if isinstance(action, str):
                found.add(action)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(response.get("trace", {}).get("guardrail", {}))
    if "BLOCKED" in found:
        return "blocked"
    if "ANONYMIZED" in found:
        return "masked"
    if response.get("stopReason") == "guardrail_intervened":
        return "blocked"  # intervened without a readable trace: treat as the stricter outcome
    return "none"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class GovernedModel:
    def __init__(self, *, model_id: str, guardrail_id: str, guardrail_version: str, audit_log_group: str,
                 module: str, deployment: str, client: Any = None, logs_client: Any = None):
        missing = [name for name, value in (("guardrail_id", guardrail_id), ("guardrail_version", guardrail_version),
                                            ("audit_log_group", audit_log_group), ("model_id", model_id)) if not value]
        if missing:
            raise config.MissingSetting("governed model call needs: " + ", ".join(missing))
        if str(guardrail_version).upper() == "DRAFT":
            raise config.MissingSetting("use a published guardrail version, not DRAFT")
        self.model_id = model_id
        self.guardrail_id = guardrail_id
        self.guardrail_version = str(guardrail_version)
        self.audit_log_group = audit_log_group
        self.module = module
        self.deployment = deployment
        if client is None or logs_client is None:
            import boto3  # from the Lambda runtime

            client = client or boto3.client("bedrock-runtime")
            logs_client = logs_client or boto3.client("logs")
        self._client = client
        self._logs = logs_client
        self._stream: Optional[str] = None

    @classmethod
    def from_env(cls, **overrides: Any) -> "GovernedModel":
        settings = config.require("CARECONNECT_AI_MODEL_ID", "CARECONNECT_GUARDRAIL_ID", "CARECONNECT_GUARDRAIL_VERSION",
                                  "CARECONNECT_AI_AUDIT_LOG_GROUP", "CARECONNECT_MODULE", "CARECONNECT_DEPLOYMENT")
        return cls(model_id=settings["CARECONNECT_AI_MODEL_ID"], guardrail_id=settings["CARECONNECT_GUARDRAIL_ID"],
                   guardrail_version=settings["CARECONNECT_GUARDRAIL_VERSION"],
                   audit_log_group=settings["CARECONNECT_AI_AUDIT_LOG_GROUP"], module=settings["CARECONNECT_MODULE"],
                   deployment=settings["CARECONNECT_DEPLOYMENT"], **overrides)

    # ------------------------------------------------------------------ the call

    @staticmethod
    def content(message: dict) -> list[dict]:
        """Converse content blocks for one message: {"text": ...} or {"parts": [{"guard"|"trusted": ...}]}.

        "text" and "guard" become guardContent (checked by every input policy);
        "trusted" becomes a plain block, which the guardrail skips on input."""
        parts = message["parts"] if "parts" in message else [{"guard": message["text"]}]
        blocks: list[dict] = []
        for part in parts:
            if set(part) == {"guard"}:
                blocks.append({"guardContent": {"text": {"text": part["guard"]}}})
            elif set(part) == {"trusted"}:
                blocks.append({"text": part["trusted"]})
            else:
                raise ValueError("a message part is {'guard': text} or {'trusted': text}")
        if not any("guardContent" in b for b in blocks):
            raise ValueError("a message needs a guard part, so the guardrail checks its input")
        return blocks

    def request(self, messages: list[dict], system: Optional[str], max_tokens: int, temperature: float) -> dict:
        """The Converse request. Untrusted input goes in guardContent; see the module docstring."""
        body: dict[str, Any] = {
            "modelId": self.model_id,
            "messages": [{"role": m["role"], "content": self.content(m)} for m in messages],
            "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature},
            "guardrailConfig": {"guardrailIdentifier": self.guardrail_id, "guardrailVersion": self.guardrail_version,
                                "trace": "enabled"},
        }
        if system:
            body["system"] = [{"text": system}]
        return body

    def converse(self, *, purpose: str, messages: list[dict], system: Optional[str] = None, max_tokens: int = 512,
                 temperature: float = 0.2, conversation_id: Optional[str] = None,
                 patient_ref: Optional[str] = None) -> GovernedResult:
        record = {
            "schema_version": "1", "record_id": uuid.uuid4().hex, "time": _now_iso(), "deployment": self.deployment,
            "module": self.module, "purpose": purpose, "model_id": self.model_id, "guardrail_id": self.guardrail_id,
            "guardrail_version": self.guardrail_version, "guardrail": "none", "outcome": "error", "error_type": None,
            "latency_ms": 0, "input_tokens": None, "output_tokens": None, "bedrock_request_id": None,
            "conversation_id": conversation_id, "patient_ref": patient_ref,
        }
        started = time.monotonic()
        try:
            response = self._client.converse(**self.request(messages, system, max_tokens, temperature))
        except Exception as exc:
            record.update(latency_ms=round((time.monotonic() - started) * 1000), error_type=type(exc).__name__)
            self._audit(record)
            logs.exception("ai_call_failed", exc, purpose=purpose, record_id=record["record_id"])
            raise
        action = guardrail_action(response)
        usage = response.get("usage", {})
        record.update(
            latency_ms=round((time.monotonic() - started) * 1000), guardrail=action,
            outcome="blocked" if action == "blocked" else "ok",
            input_tokens=usage.get("inputTokens"), output_tokens=usage.get("outputTokens"),
            bedrock_request_id=response.get("ResponseMetadata", {}).get("RequestId"),
        )
        self._audit(record)
        text = "".join(block.get("text", "") for block in response.get("output", {}).get("message", {}).get("content", []))
        logs.info("ai_call", purpose=purpose, outcome=record["outcome"], guardrail=action,
                  record_id=record["record_id"], duration_ms=record["latency_ms"])
        return GovernedResult(text=text, guardrail=action, outcome=record["outcome"], record_id=record["record_id"])

    # ------------------------------------------------------------------ audit

    def _audit(self, record: dict) -> None:
        try:
            contracts.validate(AI_ACTION_SCHEMA, record)
            if self._stream is None:
                stream = f"{self.module}/{record['time'][:10]}/{uuid.uuid4().hex}"
                self._logs.create_log_stream(logGroupName=self.audit_log_group, logStreamName=stream)
                self._stream = stream
            self._logs.put_log_events(
                logGroupName=self.audit_log_group, logStreamName=self._stream,
                logEvents=[{"timestamp": int(time.time() * 1000), "message": json.dumps(record, separators=(",", ":"))}],
            )
        except Exception as exc:
            logs.exception("ai_audit_write_failed", exc, record_id=record["record_id"])
            raise AuditWriteError("AI action record couldn't be written; result withheld") from None
