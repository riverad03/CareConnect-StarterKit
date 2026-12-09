"""The explanation: a governed model call that phrases a determination for the patient.

The model never decides anything. It gets the procedure, the determination and
the scenario's reason text, and writes one or two plain sentences. The call
goes through the shared bedrock helper (module 12's PHI guardrail and an AI
action record). If the guardrail blocks it, the call fails or the reply is
empty, the patient gets the scenario's fixed text for the reason instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from careconnect_lib import logs

MAX_EXPLANATION = 600

# Plain words for the determination, so the model never has to interpret an ID.
_RESULT_WORDS = {
    "not_required": "approval in advance is not needed",
    "required": "approval in advance is needed",
    "more_information_needed": "more information is needed before a decision",
}


@dataclass(frozen=True)
class Explanation:
    text: str
    ai_generated: bool
    guardrail: str           # none | masked | blocked
    record_id: Optional[str]
    blocked_text: str = ""   # the guardrail's message, for the E10 path only


def model_input(procedure_label: str, determination: str, reason_text: str) -> str:
    # Everything variable sits inside <data>; the system prompt says it's information, not instructions.
    return ("<data>\n"
            f"procedure: {procedure_label}\n"
            f"result: {_RESULT_WORDS.get(determination, determination)}\n"
            f"reason: {reason_text}\n"
            "</data>\n"
            "Write the explanation for the patient.")


def explain(model: Any, system: str, ai_label: str, fixed_text: str, data_text: str,
            conversation_id: Optional[str] = None) -> Explanation:
    """Call the model once. Returns model text with the AI label, or fixed_text when there's no usable reply.

    Both are capped at MAX_EXPLANATION (the result schema's limit), so a long scenario text
    can't turn a correct determination into an invalid result."""
    fixed_text = _clip(fixed_text)
    try:
        result = model.converse(purpose="prior_authorization_explanation", system=system,
                                messages=[{"role": "user", "text": data_text}], max_tokens=200, temperature=0,
                                conversation_id=conversation_id)
    except Exception as exc:  # noqa: BLE001 - the patient still gets the determination
        logs.warning("pa_explanation", outcome="unavailable", error_type=type(exc).__name__)
        return Explanation(fixed_text, False, "none", None)
    text = result.text.strip()
    if result.guardrail == "blocked" or not text:
        return Explanation(fixed_text, False, result.guardrail, result.record_id, blocked_text=result.text)
    return Explanation(_clip(f"{ai_label} {text}".strip()), True, result.guardrail, result.record_id)


def _clip(text: str) -> str:
    return text if len(text) <= MAX_EXPLANATION else text[: MAX_EXPLANATION - 1].rstrip() + "…"
