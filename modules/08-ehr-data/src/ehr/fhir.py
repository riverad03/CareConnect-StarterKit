"""Build the FHIR R4 resources that write operations create, and read fields from existing ones."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

HTEST_TAG = {
    "system": "http://terminology.hl7.org/CodeSystem/v3-ActReason",
    "code": "HTEST",
    "display": "test health data",
}


def is_tagged(resource: dict) -> bool:
    return any(
        t.get("system") == HTEST_TAG["system"] and t.get("code") == HTEST_TAG["code"]
        for t in (resource.get("meta") or {}).get("tag") or []
    )


def medication_text(medication_request: dict) -> str:
    concept = medication_request.get("medicationCodeableConcept") or {}
    return concept.get("text") or ((concept.get("coding") or [{}])[0].get("display") or "")


def first_name(patient: dict) -> str:
    names = patient.get("name") or [{}]
    official = next((n for n in names if n.get("use") == "official"), names[0])
    return ((official.get("given") or [""])[0]) or ""


def phone(patient: dict) -> Optional[str]:
    """The patient's phone number (mobile first), or None."""
    phones = [t for t in patient.get("telecom") or [] if t.get("system") == "phone" and t.get("value")]
    phones.sort(key=lambda t: t.get("use") != "mobile")
    return phones[0]["value"] if phones else None


def preferred_language(patient: dict) -> Optional[str]:
    for comm in patient.get("communication") or []:
        coding = ((comm.get("language") or {}).get("coding") or [{}])[0]
        if coding.get("code"):
            return coding["code"]
    return None


def based_on_ids(resource: dict) -> list[str]:
    return [ref.get("reference", "").split("/", 1)[-1] for ref in resource.get("basedOn") or []]


def new_medication_request(patient_id: str, original: dict, now: datetime) -> dict:
    """A pending (draft) request based on an active prescription, for a clinician to act on."""
    return {
        "resourceType": "MedicationRequest",
        "id": str(uuid.uuid4()),
        "meta": {"tag": [dict(HTEST_TAG)]},
        "status": "draft",
        "intent": "order",
        "medicationCodeableConcept": original.get("medicationCodeableConcept"),
        "subject": {"reference": f"Patient/{patient_id}"},
        "basedOn": [{"reference": f"MedicationRequest/{original['id']}"}],
        "authoredOn": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "note": [{"text": "Requested by the patient through CareConnect self-service. Demo only."}],
    }


def new_appointment(patient_id: str, service: dict, start_utc: str, end_utc: str) -> dict:
    return {
        "resourceType": "Appointment",
        "id": str(uuid.uuid4()),
        "meta": {"tag": [dict(HTEST_TAG)]},
        "status": "booked",
        "serviceType": [{"coding": [{"system": "urn:careconnect:service", "code": service["id"]}], "text": service["label"]}],
        "start": start_utc,
        "end": end_utc,
        "minutesDuration": service["duration_minutes"],
        "participant": [{"actor": {"reference": f"Patient/{patient_id}"}, "status": "accepted"}],
    }

# Marks records that stand in for a system CareConnect doesn't include (here,
# a payer's or benefits team's case system).
DEMO_STAND_IN_TAG = {"system": "urn:careconnect:demo", "code": "stand-in", "display": "demo stand-in"}


CASE_INPUT_SYSTEM = "urn:careconnect:case-input"
CORRELATION_SYSTEM = "urn:careconnect:case-correlation"
EXTERNAL_CASE_SYSTEM = "urn:careconnect:servicenow"


def new_case_task(patient_id: str, case_label: str, procedure: dict, determination: str, now: datetime,
                  plan_id: str = "", conversation_id: str = "", correlation_id: str = "") -> dict:
    """A benefits case for a person to follow up on a prior authorization check. Demo stand-in.

    Task.input keeps what follow-up needs: the fictional plan, the check result and the
    conversation. correlation_id (a hash of the confirmation, not the confirmation itself)
    links the Task to its case in the connector's system; see add_external_case.
    """
    inputs = [(code, value) for code, value in (("plan", plan_id), ("determination", determination),
                                                ("conversation", conversation_id)) if value]
    task = {
        "resourceType": "Task",
        "id": str(uuid.uuid4()),
        "meta": {"tag": [dict(HTEST_TAG), dict(DEMO_STAND_IN_TAG)]},
        "status": "requested",
        "intent": "order",
        "priority": "routine",
        "code": {"coding": [{"system": "urn:careconnect:case", "code": "benefits_case"}], "text": case_label},
        "description": f"Follow up on prior authorization for {procedure['label']} "
                       f"(check result: {determination}). Fictional demo rules, not a payer's decision.",
        "focus": {"identifier": {"system": "urn:careconnect:procedure", "value": procedure["id"]}},
        "for": {"reference": f"Patient/{patient_id}"},
        "authoredOn": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "note": [{"text": "Opened by the patient through CareConnect self-service. Demo only."}],
        "input": [{"type": {"coding": [{"system": CASE_INPUT_SYSTEM, "code": code}]}, "valueString": value}
                  for code, value in inputs],
    }
    if correlation_id:
        task["identifier"] = [{"system": CORRELATION_SYSTEM, "value": correlation_id}]
    return task


def new_communication_request(patient_id: str, topic: dict, label: str, now: datetime) -> dict:
    """A request for a person to contact the patient about a topic. Wording comes from the scenario."""
    return {
        "resourceType": "CommunicationRequest",
        "id": str(uuid.uuid4()),
        "meta": {"tag": [dict(HTEST_TAG)]},
        "status": "active",
        "priority": "routine",
        "category": [{"coding": [{"system": "urn:careconnect:request-topic", "code": topic["id"]}], "text": label}],
        "subject": {"reference": f"Patient/{patient_id}"},
        "authoredOn": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "payload": [{"contentString": topic["label"]}],
        "note": [{"text": "Requested by the patient through CareConnect self-service. Demo only."}],
    }


def case_input(task: dict, code: str) -> str:
    return next((i.get("valueString", "") for i in task.get("input") or []
                 if any(c.get("system") == CASE_INPUT_SYSTEM and c.get("code") == code
                        for c in (i.get("type") or {}).get("coding") or [])), "")


def task_identifier(task: dict, system: str) -> str:
    return next((i.get("value", "") for i in task.get("identifier") or [] if i.get("system") == system), "")


def add_external_case(task: dict, number: str) -> dict:
    """The Task with the connector's case number added (once)."""
    if not task_identifier(task, EXTERNAL_CASE_SYSTEM):
        task.setdefault("identifier", []).append({"system": EXTERNAL_CASE_SYSTEM, "value": number})
    return task
