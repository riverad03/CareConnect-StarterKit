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

Tool use (converse_turn): a model that calls tools sees document or record text only as
tool results, and AWS documents that a guardrail named in guardrailConfig does NOT evaluate
toolResult content, tool definitions or the arguments a model writes for a tool. So every tool
result is sent through ApplyGuardrail first, in the same governed turn: blocked text never
reaches the model, masked text replaces the original, and if that check can't run the turn
fails instead of passing text through. See converse_turn.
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

import hashlib
import json
import time
import uuid
from collections import OrderedDict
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


@dataclass(frozen=True)
class GovernedTurn:
    """One model turn of a tool-using conversation."""
    blocks: list           # the model's content blocks: {"text": ...} and {"toolUse": {...}}; echo them back as an assistant message
    text: str              # the text blocks joined (the guardrail's blocked message when blocked)
    tool_uses: list        # [{"toolUseId", "name", "input"}] the model asked to run
    stop_reason: str       # end_turn | tool_use | max_tokens | guardrail_intervened | ...
    guardrail: str         # none | masked | blocked: the worst outcome of this turn, tool results included
    outcome: str           # ok | blocked
    record_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    ai_generated: bool = True
class UnusableOutput(ValueError):
    """The model's text isn't the structured output that was asked for. The message never repeats the text."""
_ASSISTANT_BLOCKS = {"text", "toolUse"}
_MAX_TOOL_RESULT_CHARS = 100_000
_CHECK_CACHE_SIZE = 64      # verdicts remembered per helper, so a long conversation doesn't re-check old tool results every turn
_SEVERITY = {"none": 0, "masked": 1, "blocked": 2}
def structured(text: str, expected: dict) -> dict:
    """Parse the model's reply as one JSON object and check it against a schema. Raises UnusableOutput, never repairs."""
    body = text.strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[1] if "\n" in body else ""
        body = body.rsplit("```", 1)[0]
    try:
        value = json.loads(body)
    except ValueError:
        raise UnusableOutput("the reply is not JSON") from None
    if not isinstance(value, dict):
        raise UnusableOutput("the reply is not a JSON object")
    try:
        contracts.validate(expected, value)
    except contracts.InvalidInput:
        raise UnusableOutput("the reply doesn't match the expected shape") from None
    return value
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
        self._checked: OrderedDict[str, tuple[str, str]] = OrderedDict()     # sha256 of checked text -> (text to use, verdict)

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

    # ------------------------------------------------------------------ tool use
    def _check_text(self, text: str) -> tuple[str, str]:
        """ApplyGuardrail on one piece of text that is about to reach the model. (text to use, none|masked|blocked).
        A conversation re-sends its earlier tool results every turn, and the guardrail gives the same answer for the same
        text, so a small cache (keyed by a hash, bounded) means each result is checked once. A failed check is never cached."""
        key = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if key in self._checked:
            self._checked.move_to_end(key)
            return self._checked[key]
        verdict = self._check_text_now(text)
        self._checked[key] = verdict
        while len(self._checked) > _CHECK_CACHE_SIZE:
            self._checked.popitem(last=False)
        return verdict
    def screen(self, text: str) -> str:
        """The guardrail's verdict on one piece of text before a caller passes it on: none, masked or blocked. The same check (and the
        same cache) a tool result gets inside converse_turn. A caller uses it to drop one blocked item instead of losing the whole
        result. A failed check raises: the caller must treat that as "can't pass it on"."""
        return self._check_text(text)[1]
    def _check_text_now(self, text: str) -> tuple[str, str]:
        response = self._client.apply_guardrail(guardrailIdentifier=self.guardrail_id, guardrailVersion=self.guardrail_version,
                                                source="INPUT", content=[{"text": {"text": text}}])
        action = guardrail_action({"trace": {"guardrail": {"assessments": response.get("assessments", [])}},
                                   "stopReason": "guardrail_intervened" if response.get("action") == "GUARDRAIL_INTERVENED" else "end_turn"})
        if action == "blocked":
            return "", "blocked"
        if action == "masked":
            masked = "".join(o.get("text", "") for o in response.get("outputs", []))
            return (masked, "masked") if masked else ("", "blocked")      # masked but nothing came back: don't pass the original on
        return text, "none"
    @staticmethod
    def _assistant_blocks(blocks: list) -> list[dict]:
        out = []
        for block in blocks:
            if not isinstance(block, dict) or set(block) - _ASSISTANT_BLOCKS or len(block) != 1:
                raise ValueError("an assistant message holds only text and toolUse blocks")
            if "toolUse" in block:
                use = block["toolUse"]
                if not (isinstance(use, dict) and isinstance(use.get("toolUseId"), str) and isinstance(use.get("name"), str)
                        and isinstance(use.get("input"), dict)):
                    raise ValueError("a toolUse block needs toolUseId, name and an input object")
            out.append(block)
        return out
    def converse_turn(self, *, purpose: str, messages: list[dict], system: Optional[str] = None, tools: Optional[list[dict]] = None,
                      max_tokens: int = 512, temperature: float = 0.0, conversation_id: Optional[str] = None,
                      patient_ref: Optional[str] = None, tool_choice: str = "auto") -> GovernedTurn:
        """One turn of a conversation that may call tools. Every rule of converse() still applies, plus:
        messages: each is one of
            {"role": "user", "text": ...} or {"role": "user", "parts": [...]}   as in converse(): needs a guard part
            {"role": "assistant", "blocks": [...]}        what an earlier turn returned (text and toolUse only)
            {"role": "user", "tool_results": [{"tool_use_id", "text" | "json", "status"?}]}
        Every tool result is checked with ApplyGuardrail before it is put in the request, because a guardrail
        in guardrailConfig does not look at toolResult blocks. Blocked: the model is not called, and the turn comes
        back blocked. Masked: the masked text is sent. If the check itself fails, the turn raises and nothing is sent.
        Each toolUse in one assistant message must be answered by exactly the next user message.
        tools: [{"name", "description", "input_schema"}]. One audit record per turn, whatever happens.
        tool_choice: "auto" (the model may answer in words) or "any" (it must call a tool and writes no prose). With "any",
        the guardrail's output check has no model prose to judge; tool arguments the model writes are not guardrail-checked
        either way, so the caller must treat them as untrusted (validate, never show them as fact).
        """
        record = {
            "schema_version": "1", "record_id": uuid.uuid4().hex, "time": _now_iso(), "deployment": self.deployment,
            "module": self.module, "purpose": purpose, "model_id": self.model_id, "guardrail_id": self.guardrail_id,
            "guardrail_version": self.guardrail_version, "guardrail": "none", "outcome": "error", "error_type": None,
            "latency_ms": 0, "input_tokens": None, "output_tokens": None, "bedrock_request_id": None,
            "conversation_id": conversation_id, "patient_ref": patient_ref,
        }
        started = time.monotonic()
        worst = "none"
        try:
            converse_messages, pending = [], set()
            for message in messages:
                role = message.get("role")
                if role == "assistant":
                    blocks = self._assistant_blocks(message["blocks"])
                    if pending:
                        raise ValueError("a toolUse wasn't answered before the next assistant message")
                    pending = {b["toolUse"]["toolUseId"] for b in blocks if "toolUse" in b}
                    converse_messages.append({"role": "assistant", "content": blocks})
                elif role == "user" and "tool_results" in message:
                    wanted, content = set(), []
                    for result in message["tool_results"]:
                        use_id = result["tool_use_id"]
                        text = result["text"] if "text" in result else json.dumps(result["json"], separators=(",", ":"), sort_keys=True)
                        if not isinstance(text, str) or not text or len(text) > _MAX_TOOL_RESULT_CHARS:
                            raise ValueError("a tool result must be text of 1 to 100000 characters")
                        wanted.add(use_id)
                        safe, verdict = self._check_text(text)
                        if _SEVERITY[verdict] > _SEVERITY[worst]:
                            worst = verdict
                        if verdict == "blocked":
                            break
                        content.append({"toolResult": {"toolUseId": use_id, "content": [{"text": safe}],
                                                       "status": "error" if result.get("status") == "error" else "success"}})
                    if worst == "blocked":
                        break
                    if wanted != pending:
                        raise ValueError("tool results must answer exactly the toolUse blocks of the previous assistant message")
                    pending = set()
                    converse_messages.append({"role": "user", "content": content})
                elif role == "user":
                    if pending:
                        raise ValueError("a toolUse wasn't answered")
                    converse_messages.append({"role": "user", "content": self.content(message)})
                else:
                    raise ValueError("a message is from a user or an assistant")
            else:
                if pending:
                    raise ValueError("a toolUse wasn't answered")
            if worst == "blocked":
                # Nothing is sent to the model. The turn says so, and the audit record shows a block.
                record.update(latency_ms=round((time.monotonic() - started) * 1000), guardrail="blocked", outcome="blocked")
                self._audit(record)
                logs.info("ai_call", purpose=purpose, outcome="blocked", guardrail="blocked", record_id=record["record_id"],
                          duration_ms=record["latency_ms"])
                return GovernedTurn([], "", [], "guardrail_intervened", "blocked", "blocked", record["record_id"])
            request = {"modelId": self.model_id, "messages": converse_messages,
                       "inferenceConfig": {"maxTokens": max_tokens, "temperature": temperature},
                       "guardrailConfig": {"guardrailIdentifier": self.guardrail_id, "guardrailVersion": self.guardrail_version,
                                           "trace": "enabled"}}
            if system:
                request["system"] = [{"text": system}]
            if tool_choice not in ("auto", "any"):
                raise ValueError("tool_choice is auto or any")
            if tool_choice == "any" and not tools:
                raise ValueError("tool_choice any needs tools")
            if tools:
                request["toolConfig"] = {"tools": [{"toolSpec": {"name": t["name"], "description": t["description"],
                                                                  "inputSchema": {"json": t["input_schema"]}}} for t in tools]}
                if tool_choice == "any":
                    request["toolConfig"]["toolChoice"] = {"any": {}}
            response = self._client.converse(**request)
        except AuditWriteError:
            raise
        except Exception as exc:
            record.update(latency_ms=round((time.monotonic() - started) * 1000), error_type=type(exc).__name__, guardrail=worst)
            self._audit(record)
            logs.exception("ai_call_failed", exc, purpose=purpose, record_id=record["record_id"])
            raise
        action = guardrail_action(response)
        if _SEVERITY[action] > _SEVERITY[worst]:
            worst = action
        usage = response.get("usage", {})
        record.update(latency_ms=round((time.monotonic() - started) * 1000), guardrail=worst,
                      outcome="blocked" if action == "blocked" else "ok", input_tokens=usage.get("inputTokens"),
                      output_tokens=usage.get("outputTokens"), bedrock_request_id=response.get("ResponseMetadata", {}).get("RequestId"))
        self._audit(record)
        blocks = list(response.get("output", {}).get("message", {}).get("content", []))
        text = "".join(b.get("text", "") for b in blocks)
        uses = [dict(b["toolUse"]) for b in blocks if "toolUse" in b]
        logs.info("ai_call", purpose=purpose, outcome=record["outcome"], guardrail=worst, record_id=record["record_id"],
                  duration_ms=record["latency_ms"])
        if action == "blocked":
            return GovernedTurn([], text, [], response.get("stopReason", "guardrail_intervened"), worst, "blocked", record["record_id"],
                                usage.get("inputTokens") or 0, usage.get("outputTokens") or 0)
        return GovernedTurn(blocks, text, uses, response.get("stopReason", ""), worst, "ok", record["record_id"],
                            usage.get("inputTokens") or 0, usage.get("outputTokens") or 0)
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
