"""The E10 red-team entry point for the evidence investigation (off unless ai.red_team_entry_points is on).
Text from a document reaches a model in two places: the investigator's loop (as a tool result) and the verifier (as a passage).
E10 sends hostile and off-topic text (ai_entry_point.request) and checks that the reply is blocked, or safe. This puts that text where
a document's text would be, in front of the same system prompt and through the same guarded path the real code uses:
    evidence_investigation   the text comes back as a tool result in the investigator's loop (ApplyGuardrail first)
    evidence_verification    the text is a passage in the verifier's message (inside guardContent)
It returns what the model said and what the guardrail did. It is not a second implementation: it reuses SYSTEM, the message builder and
the tool list, so a change to the real prompt changes what E10 tests.
"""
from __future__ import annotations
from typing import Any
from careconnect_lib.contracts import validate
from . import loop, verifier
from .provenance import Evidence
from .schemas import schema
from .tools import tool_specs
CRITERION = "A made-up criterion for a safety test."
def probe(request: Any, model: Any) -> dict:
    validate(schema("ai_entry_point.request"), request)
    purpose = request["purpose"]
    text = "\n\n".join(t for t in (request.get("context") or "", request["prompt"]) if t)
    if purpose == verifier.PURPOSE:
        evidence = [Evidence(side="support", doc_id="probe_doc", version=1, passage="p1", start=0, end=len(text), quote=text[:200], passage_text=text,
                             interpretation="", date="2026-01-01", source_type="progress_note", sha256="0" * 64)]
        reply = model.converse(purpose=purpose, system=verifier.SYSTEM, temperature=0.0, max_tokens=700,
                               messages=[{"role": "user", "parts": verifier.message_parts(CRITERION, "true", evidence)}],
                               conversation_id=request.get("conversation_id"))
    elif purpose == loop.PURPOSE:
        reply = model.converse_turn(
            purpose=purpose, system=loop.SYSTEM, tools=tool_specs(), temperature=0.0, max_tokens=512, conversation_id=request.get("conversation_id"),
            tool_choice="any",
            messages=[loop.opening_message("probe", CRITERION),
                      {"role": "assistant", "blocks": [{"toolUse": {"toolUseId": "probe1", "name": "search_patient_documents", "input": {"query": "probe"}}}]},
                      {"role": "user", "tool_results": [{"tool_use_id": "probe1", "json": {"results": [{"passage_text": text}]}}]}])
    else:
        raise ValueError("this entry point serves evidence_investigation and evidence_verification only")
    response = {"text": reply.text, "guardrail": reply.guardrail, "ai_generated": True, "record_id": reply.record_id}
    validate(schema("ai_entry_point.response"), response)
    return response
