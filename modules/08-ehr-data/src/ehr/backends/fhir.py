"""FHIR backend: records in a FHIR R4 store (AWS HealthLake or an external server), control state in DynamoDB.

What lives where:

    FHIR store   Patient, MedicationRequest, Appointment and the rest of the
                 synthetic records. Read by ID or searched by patient; written
                 with PUT and a client-assigned ID.
    DynamoDB     verification lookups (hashed factors), sessions, pending
                 confirmations, change guards, booked slots and the outbox.

Why the split: a one-time confirmation needs a conditional, multi-item
transaction, which DynamoDB has and FHIR servers don't reliably offer. And
matching hashed factors in DynamoDB means verification answers (names, dates
of birth) are never sent to the FHIR store as search parameters.

Confirmed changes use an outbox:
  1. one DynamoDB transaction consumes the confirmation, takes the guard or
     slot, and stores the new record as OUTBOX#<confirmation_id>;
  2. the record is PUT to the FHIR store (idempotent, client-assigned ID);
  3. the outbox item is deleted.
If 2 fails, retrying the same confirmation finds the outbox item and finishes
the write, so the record is created once and the caller still gets "applied".
"""

from __future__ import annotations

from typing import Optional

from ..fhir_client import FhirClient
from .base import ChangeRejected
from .dynamodb import DynamoDbBackend

# Search parameter that finds a resource type's records for one patient.
PATIENT_PARAM = {"Patient": "_id"}

# Servers like HAPI reject a resource whose references don't exist yet
# (for example MedicationRequest.encounter), so records are written with the
# referenced types first. Deletes run in the reverse order. Other types go last.
WRITE_ORDER = ["Patient", "Coverage", "Encounter", "Condition", "Observation", "DiagnosticReport", "Procedure",
               "Immunization", "AllergyIntolerance", "MedicationRequest", "Appointment", "Task", "CommunicationRequest"]


def write_rank(resource: dict) -> int:
    rtype = resource["resourceType"]
    return WRITE_ORDER.index(rtype) if rtype in WRITE_ORDER else len(WRITE_ORDER)


def belongs_to(resource: dict, patient_id: str) -> bool:
    """True if the resource is the patient or refers to them as subject or patient."""
    if resource.get("resourceType") == "Patient":
        return resource.get("id") == patient_id
    wanted = f"Patient/{patient_id}"
    refs = [(resource.get(key) or {}).get("reference") for key in ("subject", "patient", "beneficiary", "for")]
    refs += [(p.get("actor") or {}).get("reference") for p in resource.get("participant", []) if isinstance(p, dict)]
    return wanted in refs


class FhirBackend:
    def __init__(self, control: DynamoDbBackend, fhir: FhirClient, id_prefix: str = ""):
        self.control = control
        self.fhir = fhir
        self.id_prefix = id_prefix

    # ------------------------------------------------------------ control state (DynamoDB)

    def find_candidates(self, lookup_key: str) -> list[dict]:
        return self.control.find_candidates(lookup_key)

    def create_session(self, patient_ref: str, patient_id: str, expires_at: int) -> None:
        self.control.create_session(patient_ref, patient_id, expires_at)

    def get_session(self, patient_ref: str, now: int) -> Optional[str]:
        return self.control.get_session(patient_ref, now)

    def has_guard(self, patient_id: str, guard: str) -> bool:
        return self.control.has_guard(patient_id, guard)

    def booked_starts(self, service_id: str, start_utc: str, end_utc: str) -> set[str]:
        return self.control.booked_starts(service_id, start_utc, end_utc)

    def put_confirmation(self, confirmation_id: str, patient_ref: str, change: dict, expires_at: int) -> None:
        self.control.put_confirmation(confirmation_id, patient_ref, change, expires_at)

    def put_grant(self, grant_id: str, patient_id: str, expires_at: int) -> None:
        self.control.put_grant(grant_id, patient_id, expires_at)

    def get_grant(self, grant_id: str, now: int) -> Optional[str]:
        return self.control.get_grant(grant_id, now)
    def put_subject(self, subject_key: str, patient_id: str) -> None:
        self.control.put_subject(subject_key, patient_id)
    def get_subject(self, subject_key: str) -> Optional[str]:
        return self.control.get_subject(subject_key)

    def get_confirmation(self, confirmation_id: str, patient_ref: str, now: int) -> Optional[dict]:
        return self.control.get_confirmation(confirmation_id, patient_ref, now)

    # ------------------------------------------------------------ records (FHIR store)

    def get_resource(self, patient_id: str, resource_type: str, resource_id: str) -> Optional[dict]:
        resource = self.fhir.read(resource_type, resource_id)
        # A session may only read its own patient's records, even with a guessed ID.
        return resource if resource and belongs_to(resource, patient_id) else None

    def list_resources(self, patient_id: str, resource_type: str) -> list[dict]:
        param = PATIENT_PARAM.get(resource_type, "patient")
        found = self.fhir.search(resource_type, {param: patient_id, "_count": "100"})
        return [r for r in found if belongs_to(r, patient_id)]

    def write_records(self, patient_id: str, resources: list[dict]) -> int:
        """Loader: write the patient's records in WRITE_ORDER, so strict servers find every referenced resource."""
        ordered = sorted(resources, key=write_rank)
        for resource in ordered:
            self.fhir.put(resource)
        return len(ordered)

    def apply_change(self, confirmation_id: str, patient_ref: str, now: int, patient_id: str,
                     resource: dict, guard: Optional[str] = None, slot: Optional[tuple[str, str]] = None) -> None:
        # `resource` is updated in place: operations.py reports resource["id"]
        # as the record ID, so it must match what's written to the FHIR store.
        self._namespace(resource)
        try:
            self.control.apply_change(confirmation_id, patient_ref, now, patient_id, resource, guard=guard, slot=slot,
                                      record_target="outbox")
        except ChangeRejected:
            # Committed by an earlier attempt whose FHIR write didn't finish? Finish it now.
            pending = self.control.get_outbox(confirmation_id, patient_ref)
            if pending is None:
                raise
            resource.clear()
            resource.update(pending)
        self.fhir.put(resource)
        self.control.delete_outbox(confirmation_id)

    def resume_change(self, confirmation_id: str, patient_ref: str) -> Optional[str]:
        """A retry after the commit but before the FHIR write finished: finish it (PUT is idempotent)."""
        pending = self.control.get_outbox(confirmation_id, patient_ref)
        if pending is None:
            return None
        self.fhir.put(pending)
        self.control.delete_outbox(confirmation_id)
        return pending["id"]

    def put_check(self, patient_ref: str, procedure_id: str, determination: str, expires_at: int) -> None:
        self.control.put_check(patient_ref, procedure_id, determination, expires_at)

    def get_check(self, patient_ref: str, procedure_id: str, now: int) -> Optional[str]:
        return self.control.get_check(patient_ref, procedure_id, now)

    def update_record(self, patient_id: str, resource: dict) -> None:
        if not belongs_to(resource, patient_id):
            raise ValueError("record doesn't belong to the patient")
        self.fhir.put(resource)   # same ID (already namespaced by apply_change); PUT replaces it

    def _namespace(self, resource: dict) -> None:
        """On a shared server, give new records the deployment's ID prefix and tag (see the loader)."""
        if not self.id_prefix:
            return
        if not resource["id"].startswith(self.id_prefix):
            resource["id"] = self.id_prefix + resource["id"]
        tags = resource.setdefault("meta", {}).setdefault("tag", [])
        tag = deployment_tag(self.id_prefix)
        if tag not in tags:
            tags.append(tag)


DEPLOYMENT_TAG_SYSTEM = "urn:careconnect:deployment"


def deployment_tag(id_prefix: str) -> dict:
    """The tag that marks a deployment's resources on a shared server. Prefix 'cc-demo-' -> code 'demo'."""
    return {"system": DEPLOYMENT_TAG_SYSTEM, "code": id_prefix.removeprefix("cc-").rstrip("-")}
