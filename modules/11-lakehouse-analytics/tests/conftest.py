"""Synthetic Genesys Cloud analytics details responses for module 11 tests.

Shaped like the analytics conversation details jobs results (checked in the sandbox,
17 November 2026). Every value is made up. Sensitive-looking values are planted on
purpose, so the tests can check they never reach a curated row.
"""

from __future__ import annotations

import copy

import pytest

# Planted values that must never appear in curated rows.
SENSITIVE = ["Alex Testerson", "+15550100001", "pr_EXAMPLE-patient-ref-000000000000",
             "Patient asked about a symptom and wants a nurse.", "I have chest pain", "alex@example.com"]


def _customer(attributes: dict, media: str = "message", metrics=None) -> dict:
    return {
        "participantId": "p-cust", "participantName": "Alex Testerson", "purpose": "customer",
        "attributes": {**attributes, "careconnect.patient_ref": "pr_EXAMPLE-patient-ref-000000000000",
                       "careconnect.handoff_summary": "Patient asked about a symptom and wants a nurse.",
                       "unrelated.email": "alex@example.com"},
        "sessions": [{"mediaType": media, "ani": "tel:+15550100001", "metrics": metrics or [],
                      "segments": [{"segmentType": "interact"}]}],
    }


def _flow_participant(purpose: str, name: str, ftype: str, exit_reason: str, transfer=None, t_flow=60000, bots=0) -> dict:
    flow = {"flowName": name, "flowType": ftype, "exitReason": exit_reason, "flowId": "f-1", "flowVersion": "1.0"}
    if transfer:
        flow["transferType"] = transfer
        flow["transferTargetName"] = "Nurse Line (demo)"
    metrics = [{"name": "tFlow", "value": t_flow}]
    if bots:
        metrics.append({"name": "nBotInteractions", "value": bots})
    return {"participantId": f"p-{purpose}", "purpose": purpose,
            "sessions": [{"mediaType": "message", "flow": flow, "metrics": metrics}]}


CONTAINED = {
    "conversationId": "00000000-0000-4000-8000-0000000000a1",
    "conversationStart": "2026-11-17T14:20:00.000Z",
    "conversationEnd": "2026-11-17T14:23:10.000Z",
    "originatingDirection": "inbound",
    "participants": [
        _customer({"careconnect.intent": "prescription_refill", "careconnect.verified": "true",
                   "careconnect.journey_step": "2", "careconnect.channel": "web"}),
        _flow_participant("workflow", "Example Inbound Message Flow (demo)", "inboundshortmessage", "DISCONNECT"),
        _flow_participant("botflow", "Example Bot Flow (demo)", "digitalbot", "DISCONNECT", t_flow=120400, bots=6),
    ],
}

HANDOFF = {
    "conversationId": "00000000-0000-4000-8000-0000000000a2",
    "conversationStart": "2026-11-17T14:10:00.000Z",
    "conversationEnd": "2026-11-17T14:14:30.000Z",
    "participants": [
        _customer({"careconnect.intent": "symptom_report", "careconnect.verified": "true",
                   "careconnect.journey_step": "2", "careconnect.handoff_category": "red_flag",
                   "careconnect.handoff_route": "nurse_line"}),
        _flow_participant("botflow", "Example Bot Flow (demo)", "digitalbot", "TRANSFER", transfer="ACD", bots=3),
        {"participantId": "p-acd", "purpose": "acd", "sessions": [{"mediaType": "message",
                                                                   "metrics": [{"name": "tAcd", "value": 41000}]}]},
    ],
}

VOICE_AGENT = {
    "conversationId": "00000000-0000-4000-8000-0000000000a3",
    "conversationStart": "2026-11-17T15:00:00.000Z",
    "participants": [   # still open: no conversationEnd
        _customer({"careconnect.intent": "billing_question", "careconnect.verified": "false",
                   "careconnect.reason_code": "intent_needs_person"}, media="voice"),
        _flow_participant("ivr", "Example Voice Flow (demo)", "inboundcall", "TRANSFER", transfer="ACD"),
        {"participantId": "p-acd", "purpose": "acd", "sessions": [{"mediaType": "voice"}]},
        {"participantId": "p-agent", "purpose": "agent", "participantName": "Agent Example", "sessions": [{"mediaType": "voice"}]},
    ],
}


@pytest.fixture
def conversations():
    return copy.deepcopy([CONTAINED, HANDOFF, VOICE_AGENT])
