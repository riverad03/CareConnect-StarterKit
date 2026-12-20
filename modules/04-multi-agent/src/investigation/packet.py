"""Rules for an evidence packet that a schema can't express (spec task 3.4, requirement R06).
A packet is the investigator's proposal for a person to check. It is not a fact. These rules keep a
packet honest about what was found:
- A "supports" packet must cite something, and a "conflicting" packet must cite both sides.
- "unknown" cites nothing and says what is missing. No result means unknown, never false.
- A packet may only cite a passage that was actually read in this run. A passage seen only as a search
  snippet, or never seen, can't be cited, so a model can't invent evidence it didn't read.
- stop_reason has to fit the assessment (a supports packet was submitted, a conflict is a conflict).
A refusal gives a short fixed code and never repeats the packet.
"""
from __future__ import annotations
from typing import Iterable
from careconnect_lib.contracts import InvalidInput, validate
from .schemas import schema
SUPPORTS = ("supports_true", "supports_false")
class PacketRejected(ValueError):
    """The packet breaks a rule. `code` is a short fixed word, safe to log."""
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
def cited(packet: dict) -> list[str]:
    """Every passage the packet cites, as 'alias:version:passage'."""
    return [f"{e['doc']}:{e['version']}:{e['passage']}" for e in packet["support"] + packet["contradictions"]]
def check_packet(packet: dict, criterion_id: str, read_passages: Iterable[str]) -> dict:
    """Return the packet if it follows the rules, else raise PacketRejected.
    read_passages: 'alias:version:passage' for each passage read in this run (from the tool trace)."""
    try:
        validate(schema("evidence_packet"), packet)
    except InvalidInput:
        raise PacketRejected("invalid_shape") from None
    if packet["criterion_id"] != criterion_id:
        raise PacketRejected("wrong_criterion")
    assessment, support, contra = packet["assessment"], packet["support"], packet["contradictions"]
    if assessment in SUPPORTS and (not support or contra):
        raise PacketRejected("supports_needs_support_and_no_contradiction")        # a contradiction makes it conflicting
    if assessment == "conflicting" and not (support and contra):
        raise PacketRejected("conflict_needs_both_sides")
    if assessment == "unknown" and (support or contra or not packet["gaps"]):
        raise PacketRejected("unknown_cites_nothing_and_names_a_gap")
    expected_stop = {"conflicting": {"conflict"}, "supports_true": {"packet_submitted"}, "supports_false": {"packet_submitted"}}
    if assessment in expected_stop and packet["stop_reason"] not in expected_stop[assessment]:
        raise PacketRejected("stop_reason_doesnt_fit")
    read = set(read_passages)
    if any(ref not in read for ref in cited(packet)):
        raise PacketRejected("cites_a_passage_that_was_not_read")
    for entry in support + contra:
        if not 0 <= entry["start"] < entry["end"]:
            raise PacketRejected("bad_offsets")
    return packet
# What a stopped investigation says, in fixed words. Never text from a model or a document.
STOP_GAPS = {
    "no_results": "No document mentions the criterion.",
    "cap_tools": "The search stopped at its limit on tool calls before reaching a conclusion.",
    "cap_turns": "The search stopped at its limit on model turns before reaching a conclusion.",
    "cap_time": "The search stopped at its time limit before reaching a conclusion.",
    "cap_tokens": "The search stopped at its limit on model use before reaching a conclusion.",  # pragma: allowlist secret (a fixed message)
    "no_progress": "The search stopped because it was repeating itself.",
    "tool_denied": "The search stopped because a tool call was refused.",
    "unusable_output": "The search ended without a usable result.",
    "guardrail_blocked": "The search stopped because a safety check blocked the text.",
    "model_error": "The search stopped because the model could not be used.",
}
def stop_packet(criterion_id: str, stop_reason: str) -> dict:
    """The packet for an investigation that didn't reach a valid submission. It says nothing is known, never a negative.
    Nothing the model found on the way is kept: a partial result is not a result."""
    return {"criterion_id": criterion_id, "assessment": "unknown", "support": [], "contradictions": [],
            "gaps": [STOP_GAPS[stop_reason]], "stop_reason": stop_reason}
