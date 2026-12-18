"""The storage interface every EHR backend implements.

operations.py only talks to this interface, so swapping DynamoDB for
HealthLake or an external FHIR server (Slice 2) doesn't change the operations
or their contracts.
"""

from __future__ import annotations

from typing import Optional, Protocol


class ChangeRejected(Exception):
    """apply_change couldn't apply the change. reason_code says why (safe to log)."""

    def __init__(self, reason_code: str):
        super().__init__(reason_code)
        self.reason_code = reason_code


class EhrBackend(Protocol):
    # Verification
    def find_candidates(self, lookup_key: str) -> list[dict]:
        """[{"patient_id": str, "disambiguation": {factor: hash}}] for a primary-factor lookup key."""

    def create_session(self, patient_ref: str, patient_id: str, expires_at: int) -> None: ...

    def get_session(self, patient_ref: str, now: int) -> Optional[str]:
        """The patient ID for a live session, else None."""

    # Follow-up grants (module 10 reminders)
    def put_grant(self, grant_id: str, patient_id: str, expires_at: int) -> None: ...

    def get_grant(self, grant_id: str, now: int) -> Optional[str]:
        """The patient ID for a live follow-up grant, else None."""

    # Subject index (module 04): subject_key -> patient ID, so a review task kept longer than a session can re-read facts
    def put_subject(self, subject_key: str, patient_id: str) -> None: ...
    def get_subject(self, subject_key: str) -> Optional[str]:
        """The patient ID an operation earlier indexed under this opaque key, else None."""
    # Records
    def get_resource(self, patient_id: str, resource_type: str, resource_id: str) -> Optional[dict]: ...

    def list_resources(self, patient_id: str, resource_type: str) -> list[dict]: ...

    def has_guard(self, patient_id: str, guard: str) -> bool:
        """True if a change guard (for example a pending request on a medication) exists."""

    # Scheduling
    def booked_starts(self, service_id: str, start_utc: str, end_utc: str) -> set[str]: ...

    # Two-step changes
    def put_confirmation(self, confirmation_id: str, patient_ref: str, change: dict, expires_at: int) -> None: ...

    def get_confirmation(self, confirmation_id: str, patient_ref: str, now: int) -> Optional[dict]:
        """The pending change, if the confirmation exists, belongs to patient_ref and hasn't expired."""

    def apply_change(self, confirmation_id: str, patient_ref: str, now: int, patient_id: str,
                     resource: dict, guard: Optional[str] = None, slot: Optional[tuple[str, str]] = None) -> None:
        """Atomically consume the confirmation and write the resource (and guard or slot booking).

        Raises ChangeRejected("invalid_confirmation" | "already_requested" | "slot_taken").
        """

    def resume_change(self, confirmation_id: str, patient_ref: str) -> Optional[str]:
        """Finish a change that was committed but not fully written (FHIR outbox). Returns its record ID, else None.

        Always None for DynamoDB, where commit and write are one transaction.
        """

    def update_record(self, patient_id: str, resource: dict) -> None:
        """Replace a record a change already wrote (same type and ID). Used to add the external
        case number to a benefits case Task after the case opens in the connector's system."""

    # Prior authorization checks (module 04), so a benefits case needs a real check
    def put_check(self, patient_ref: str, procedure_id: str, determination: str, expires_at: int) -> None: ...

    def get_check(self, patient_ref: str, procedure_id: str, now: int) -> Optional[str]:
        """The determination module 04 recorded for this session and procedure, if still live."""
