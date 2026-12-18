"""EHR operations, independent of the storage backend.

Each function takes the validated input, the backend, the module settings and
the current time, and returns an output dict matching
schemas/<operation>.output.schema.json.

Business outcomes (not found, not eligible, rejected) are normal results the
caller can branch on. Only programming or infrastructure errors raise.

Nothing here is specific to a use case. Wording, eligibility rules, services,
opening hours, report categories and request topics all come from settings
(the scenario pack). A feature the scenario doesn't configure answers
not_found.
"""

from __future__ import annotations

import hashlib
import secrets
import string
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from careconnect_lib.contracts import InvalidInput

from . import fhir, matching, slots
from .backends.base import ChangeRejected, EhrBackend


@dataclass
class Settings:
    verification: dict
    # Other ways to verify, by name (for example a voice profile with keyed-in
    # factors). Each has its own lookup; verify_patient picks one with "profile".
    verification_profiles: dict = field(default_factory=dict)
    medication_requests: dict = field(default_factory=dict)
    appointments: dict = field(default_factory=dict)
    confirmation: dict = field(default_factory=dict)
    # Report status (never values): which DiagnosticReport categories count and
    # which statuses mean ready or pending. Empty when the scenario has none.
    diagnostic_reports: dict = field(default_factory=dict)
    # Requests a person follows up on (FHIR CommunicationRequest), by topic.
    # Empty when the scenario has none.
    communication_requests: dict = field(default_factory=dict)
    # Prior authorization (module 04): fictional plans, the payer-to-plan map,
    # yes/no facts from Condition codes, procedures and the benefits case.
    # Empty when the scenario has no prior authorization step.
    prior_authorization: dict = field(default_factory=dict)
    session_ttl_minutes: int = 60
    followup_grant_days: int = 7
    # Where benefits cases go besides the EHR Task: None, or a function that
    # opens the case elsewhere (the ServiceNow connector) and returns its number.
    # Set by the handler, not by configuration.
    case_sink: Optional[Callable[[dict], str]] = None

    @classmethod
    def from_config(cls, config: dict) -> "Settings":
        settings = cls(
            verification=config["verification"],
            verification_profiles=config.get("verification_profiles") or {},
            medication_requests=config.get("medication_requests") or {},
            appointments=config.get("appointments") or {},
            confirmation=config.get("confirmation") or {},
            diagnostic_reports=config.get("diagnostic_reports") or {},
            communication_requests=config.get("communication_requests") or {},
            prior_authorization=config.get("prior_authorization") or {},
            session_ttl_minutes=int(config.get("session_ttl_minutes", 60)),
            followup_grant_days=int(config.get("followup_grant_days", 7)),
        )
        for profile in settings.profile_names():
            primary, disambiguation = settings.factors(profile)
            if not primary:
                raise ValueError(f"verification profile '{profile or 'default'}' has no primary factors")
            matching.check_factors(primary + disambiguation)
        return settings

    def profile_names(self) -> list[str]:
        """'' (the default verification) first, then the named profiles."""
        return [""] + sorted(self.verification_profiles)

    def factors(self, profile: str = "") -> tuple[list[str], list[str]]:
        """(primary, disambiguation) factors for a profile; '' is the default verification."""
        source = self.verification_profiles[profile] if profile else self.verification
        return list(source["primary_factors"]), list(source.get("disambiguation_factors") or [])

    @property
    def primary_factors(self) -> list[str]:
        return self.factors()[0]

    @property
    def disambiguation_factors(self) -> list[str]:
        return self.factors()[1]

    @property
    def confirmation_ttl(self) -> timedelta:
        return timedelta(minutes=int(self.confirmation.get("ttl_minutes", 10)))


def _token(prefix: str) -> str:
    alphabet = string.ascii_letters + string.digits + "-_"
    return prefix + "".join(secrets.choice(alphabet) for _ in range(32))


def _epoch(moment: datetime) -> int:
    return int(moment.timestamp())


def _utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Fmt(dict):
    """str.format_map helper that leaves unknown placeholders empty."""

    def __missing__(self, key: str) -> str:
        return ""


def _session(backend: EhrBackend, patient_ref: str, now: datetime) -> Optional[str]:
    return backend.get_session(patient_ref, _epoch(now))


NO_SESSION = {"status": "not_found", "reason_code": "session_not_found"}


# --------------------------------------------------------------------------- reads

def verify_patient(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    profile = data.get("profile") or ""
    if profile and profile not in settings.verification_profiles:
        raise InvalidInput("profile: not one of the configured verification profiles")
    primary, disambiguation = settings.factors(profile)
    values = {f: matching.normalize(f, data.get(f)) for f in primary + disambiguation}
    key = matching.lookup_key(primary, values)
    if key is None:
        return {"status": "not_found", "reason_code": "missing_factors", "needs_disambiguation": False}

    candidates = backend.find_candidates(key)
    supplied = {f: values[f] for f in disambiguation if values.get(f)}
    if supplied:
        candidates = [
            c for c in candidates
            if all(c["disambiguation"].get(f) == matching.factor_hash(f, v) for f, v in supplied.items())
        ]

    if not candidates:
        return {"status": "not_found", "reason_code": "not_found", "needs_disambiguation": False}
    if len(candidates) > 1:
        can_narrow = bool(set(disambiguation) - set(supplied))
        return {"status": "multiple_matches", "reason_code": "multiple_matches", "needs_disambiguation": can_narrow}

    patient_ref = _token("pr_")
    expires = now + timedelta(minutes=settings.session_ttl_minutes)
    backend.create_session(patient_ref, candidates[0]["patient_id"], _epoch(expires))
    return {"status": "matched", "patient_ref": patient_ref, "needs_disambiguation": False}


def get_patient_context(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    patient_id = _session(backend, data["patient_ref"], now)
    patient = patient_id and backend.get_resource(patient_id, "Patient", patient_id)
    if not patient:
        return dict(NO_SESSION)
    medications = [m for m in backend.list_resources(patient_id, "MedicationRequest") if m.get("status") == "active"]
    upcoming = [
        a for a in backend.list_resources(patient_id, "Appointment")
        if a.get("status") == "booked" and a.get("start", "") > _utc(now)
    ]
    result = {
        "status": "ok",
        "first_name": fhir.first_name(patient),
        "active_medication_count": len(medications),
        "upcoming_appointment_count": len(upcoming),
    }
    language = fhir.preferred_language(patient)
    if language:
        result["preferred_language"] = language
    return result


def list_active_medications(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    patient_id = _session(backend, data["patient_ref"], now)
    if not patient_id:
        return dict(NO_SESSION)
    active = [m for m in backend.list_resources(patient_id, "MedicationRequest") if m.get("status") == "active"]
    medications = sorted(
        (
            {"medication_id": m["id"], "display": fhir.medication_text(m)[:200], "authored_on": (m.get("authoredOn") or "")[:10]}
            for m in active
        ),
        key=lambda m: (m["display"].casefold(), m["medication_id"]),
    )[:20]
    for m in medications:
        if not m["authored_on"]:
            del m["authored_on"]
    return {"status": "ok", "medications": medications}


def _booked(backend: EhrBackend, service_id: str, now: datetime, horizon_days: int) -> set[str]:
    return backend.booked_starts(service_id, _utc(now), _utc(now + timedelta(days=horizon_days + 1)))


def list_available_slots(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    if not _session(backend, data["patient_ref"], now):
        return dict(NO_SESSION)
    service = slots.find_service(settings.appointments, data["service_id"])
    if not service:
        return {"status": "not_found", "reason_code": "unknown_service"}
    from_date = date.fromisoformat(data["from_date"]) if data.get("from_date") else None
    booked = _booked(backend, service["id"], now, settings.appointments.get("booking_horizon_days", 14))
    offered = slots.available(settings.appointments, service, now, booked, from_date=from_date, limit=10)
    return {
        "status": "ok",
        "service_label": service["label"],
        "slots": [{k: s[k] for k in ("slot_id", "start_local", "display")} for s in offered],
    }


# --------------------------------------------------------------------------- report status
#
# Only whether a report is ready, its date and whether a clinician reviewed it
# (the report names a results interpreter) leave the module. Values,
# interpretations, conclusions and the Observations behind a report are never read.

_MAX_REPORTS = 10


def _report_display(report: dict) -> str:
    code = report.get("code") or {}
    text = code.get("text") or next((c.get("display") for c in code.get("coding") or [] if c.get("display")), "")
    return (text or "")[:200]


def _report_categories(report: dict) -> set[str]:
    return {c.get("code") for cat in report.get("category") or [] for c in (cat or {}).get("coding") or [] if c.get("code")}


def _report_moment(report: dict) -> str:
    return report.get("issued") or report.get("effectiveDateTime") or ""


def list_diagnostic_reports(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    patient_id = _session(backend, data["patient_ref"], now)
    if not patient_id:
        return dict(NO_SESSION)
    config = settings.diagnostic_reports
    categories = set(config.get("categories") or [])
    if not categories:
        return {"status": "not_found", "reason_code": "not_configured"}
    ready_statuses = set(config.get("ready_statuses") or [])
    listed = ready_statuses | set(config.get("pending_statuses") or [])
    found = [
        r for r in backend.list_resources(patient_id, "DiagnosticReport")
        if r.get("status") in listed and _report_categories(r) & categories
    ]
    found.sort(key=lambda r: (_report_moment(r), r.get("id", "")), reverse=True)
    reports = []
    for report in found[:_MAX_REPORTS]:
        item = {"report_id": report["id"], "display": _report_display(report),
                "ready": report.get("status") in ready_statuses}
        if item["ready"]:
            day = _report_moment(report)[:10]
            if day:
                item["date"] = day
            item["reviewed"] = bool(report.get("resultsInterpreter"))
        reports.append(item)
    return {"status": "ok", "reports": reports}


# --------------------------------------------------------------------------- coverage (prior authorization)
#
# Module 04's prior authorization agent needs to know the patient's plan and a
# few yes/no facts, nothing else. The EHR keeps the payer's name and the
# condition codes; only the fictional plan ID and the yes/no answers leave.

# Conditions recorded in error, or ruled out, don't count as documented.
_EXCLUDED_VERIFICATION = {"entered-in-error", "refuted"}


def _plan_for(backend: EhrBackend, patient_id: str, pa: dict) -> str:
    coverages = [c for c in backend.list_resources(patient_id, "Coverage") if c.get("status") == "active"]
    if not coverages:
        return pa.get("no_coverage_plan") or pa["default_plan"]
    # Most recent first: a later period start wins.
    coverages.sort(key=lambda c: (c.get("period") or {}).get("start") or "", reverse=True)
    payors = [p.get("display") or "" for p in coverages[0].get("payor") or []]
    payer_map = pa.get("payer_map") or {}
    return next((payer_map[p] for p in payors if p in payer_map), pa["default_plan"])


def _condition_codes(condition: dict) -> set[str]:
    status = ((condition.get("verificationStatus") or {}).get("coding") or [{}])[0].get("code")
    if status in _EXCLUDED_VERIFICATION:
        return set()
    return {c.get("code") for c in (condition.get("code") or {}).get("coding") or [] if c.get("code")}


def _facts_for(backend: EhrBackend, patient_id: str, pa: dict) -> list[dict]:
    codes: set[str] = set()
    for condition in backend.list_resources(patient_id, "Condition"):
        codes |= _condition_codes(condition)
    return [{"id": f["id"], "present": bool(codes & set(f.get("condition_codes") or []))} for f in pa.get("facts") or []]


def get_coverage_summary(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    patient_id = _session(backend, data["patient_ref"], now)
    if not patient_id:
        return dict(NO_SESSION)
    pa = settings.prior_authorization
    if not pa.get("plans"):
        return {"status": "not_found", "reason_code": "coverage_not_configured"}
    return {"status": "ok", "plan_id": _plan_for(backend, patient_id, pa), "facts": _facts_for(backend, patient_id, pa)}


# Coverage facts, version 2. get_coverage_summary above answers yes/no, so a missing
# code becomes "no". This operation keeps "no" and "not known" apart, for module 04's
# evidence investigation:
#   true         a matching Condition that is confirmed (or has no verification status, as in v1)
#   false        a matching Condition marked refuted: the record says it was ruled out
#   conflicting  both of the above for the same fact
#   unknown      no matching record, or only unconfirmed, provisional, differential or
#                entered-in-error ones. Unknown is never false.
# Only the status, the source kind and a date leave: never codes, descriptions or payer names.
def _raw_codes(condition: dict) -> set[str]:
    return {c.get("code") for c in (condition.get("code") or {}).get("coding") or [] if c.get("code")}
def _condition_day(condition: dict) -> str:
    for key in ("recordedDate", "onsetDateTime"):
        value = condition.get(key)
        if isinstance(value, str) and len(value) >= 10:
            return value[:10]
    return ""
def facts_v2(conditions: list[dict], fact_definitions: list[dict]) -> list[dict]:
    """One {id, status, source, as_of} per configured fact, from the patient's Conditions."""
    result = []
    for fact in fact_definitions:
        wanted = set(fact.get("condition_codes") or [])
        confirmed: list[dict] = []
        refuted: list[dict] = []
        for condition in conditions:
            if not _raw_codes(condition) & wanted:
                continue
            verification = ((condition.get("verificationStatus") or {}).get("coding") or [{}])[0].get("code")
            if verification in (None, "confirmed"):
                confirmed.append(condition)
            elif verification == "refuted":
                refuted.append(condition)
        if confirmed and refuted:
            status = "conflicting"
        elif confirmed:
            status = "true"
        elif refuted:
            status = "false"
        else:
            status = "unknown"
        days = [_condition_day(c) for c in confirmed + refuted]
        as_of = max(days) if days and max(days) else None
        result.append({"id": fact["id"], "status": status, "source": "none" if status == "unknown" else "structured",
                       "as_of": None if status == "unknown" else as_of})
    return result
def subject_key(patient_id: str) -> str:
    """A stable, opaque name for this patient that outlives the session.
    patient_ref expires with the session, so anything kept longer (a review task, a document
    index) can't be keyed by it. This is a one-way hash of the record's ID: the raw ID never
    leaves this module, and the same patient always gets the same key. It is opaque, not secret."""
    return "sk_" + hashlib.sha256(("careconnect-subject:" + patient_id).encode("utf-8")).hexdigest()[:32]
def _facts_response(backend: EhrBackend, patient_id: str, pa: dict) -> dict:
    return {"status": "ok", "plan_id": _plan_for(backend, patient_id, pa), "subject_key": subject_key(patient_id),
            "facts": facts_v2(backend.list_resources(patient_id, "Condition"), pa.get("facts") or [])}
def get_coverage_facts_v2(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    patient_id = _session(backend, data["patient_ref"], now)
    if not patient_id:
        return dict(NO_SESSION)
    pa = settings.prior_authorization
    if not pa.get("plans"):
        return {"status": "not_found", "reason_code": "coverage_not_configured"}
    # Index the opaque key so get_coverage_facts_for_subject can find this patient after the session ends.
    backend.put_subject(subject_key(patient_id), patient_id)
    return _facts_response(backend, patient_id, pa)
def get_coverage_facts_for_subject(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    """The same answer as get_coverage_facts_v2, for a patient named by subject_key instead of a session.
    For module 04's recheck, which runs after the 60-minute patient_ref has expired. Only a key that
    get_coverage_facts_v2 returned earlier (so one that came from a verified session) can be looked up."""
    patient_id = backend.get_subject(data["subject_key"])
    if not patient_id:
        return {"status": "not_found", "reason_code": "subject_not_found"}
    pa = settings.prior_authorization
    if not pa.get("plans"):
        return {"status": "not_found", "reason_code": "coverage_not_configured"}
    return _facts_response(backend, patient_id, pa)
# --------------------------------------------------------------------------- writes (two-step)

def _ready(backend: EhrBackend, patient_ref: str, change: dict, summary: str, settings: Settings, now: datetime) -> dict:
    confirmation_id = _token("cf_")
    expires = now + settings.confirmation_ttl
    backend.put_confirmation(confirmation_id, patient_ref, change, _epoch(expires))
    return {"status": "ready", "summary": summary[:300], "confirmation_id": confirmation_id, "expires_at": _utc(expires)}


def _medication_eligibility(medication: dict, rules: dict, backend: EhrBackend, patient_id: str, now: datetime) -> Optional[str]:
    if medication.get("status") != "active":
        return "not_active"
    eligibility = rules.get("eligibility") or {}
    authored = (medication.get("authoredOn") or "")[:10]
    max_days = eligibility.get("max_days_since_authored")
    if max_days is not None and (not authored or (now.date() - date.fromisoformat(authored)).days > int(max_days)):
        return "too_old"
    text = fhir.medication_text(medication).casefold()
    if any(term.casefold() in text for term in eligibility.get("excluded_terms") or []):
        return "needs_clinician"
    if backend.has_guard(patient_id, f"MedicationRequest#{medication['id']}"):
        return "already_requested"
    return None


def prepare_medication_request(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    patient_id = _session(backend, data["patient_ref"], now)
    if not patient_id:
        return dict(NO_SESSION)
    medication = backend.get_resource(patient_id, "MedicationRequest", data["medication_id"])
    if not medication or not settings.medication_requests:
        return {"status": "not_found", "reason_code": "medication_not_found"}
    reason = _medication_eligibility(medication, settings.medication_requests, backend, patient_id, now)
    if reason:
        return {"status": "not_eligible", "reason_code": reason}
    patient = backend.get_resource(patient_id, "Patient", patient_id) or {}
    summary = settings.medication_requests.get("summary_template", "{medication}").format_map(
        _Fmt(medication=fhir.medication_text(medication), first_name=fhir.first_name(patient))
    )
    change = {"kind": "medication_request", "patient_id": patient_id, "medication_id": medication["id"]}
    return _ready(backend, data["patient_ref"], change, summary, settings, now)


def prepare_appointment(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    patient_id = _session(backend, data["patient_ref"], now)
    if not patient_id:
        return dict(NO_SESSION)
    service_id, start_utc = slots.parse_slot_id(data["slot_id"])
    service = slots.find_service(settings.appointments, service_id)
    if not service:
        return {"status": "not_found", "reason_code": "unknown_service"}
    if not slots.is_offered(settings.appointments, service, now, start_utc):
        return {"status": "not_eligible", "reason_code": "slot_unavailable"}
    if start_utc in backend.booked_starts(service_id, start_utc, start_utc):
        return {"status": "not_eligible", "reason_code": "slot_taken"}

    local = slots.parse_utc(start_utc).astimezone(ZoneInfo(settings.appointments["timezone"]))
    patient = backend.get_resource(patient_id, "Patient", patient_id) or {}
    summary = settings.appointments.get("summary_template", "{service} {start_local}").format_map(
        _Fmt(service=service["label"], start_local=slots.display(local), first_name=fhir.first_name(patient))
    )
    change = {"kind": "appointment", "patient_id": patient_id, "service_id": service_id, "start_utc": start_utc}
    return _ready(backend, data["patient_ref"], change, summary, settings, now)


def _topic(settings: Settings, topic_id: str) -> Optional[dict]:
    return next((t for t in settings.communication_requests.get("topics") or [] if t["id"] == topic_id), None)


def _request_guard(topic_id: str) -> str:
    return f"CommunicationRequest#{topic_id}"


def prepare_communication_request(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    """A request for a person to follow up on a topic. One open request per topic and patient."""
    patient_id = _session(backend, data["patient_ref"], now)
    if not patient_id:
        return dict(NO_SESSION)
    if not settings.communication_requests.get("topics"):
        return {"status": "not_found", "reason_code": "not_configured"}
    topic = _topic(settings, data["topic_id"])
    if not topic:
        return {"status": "not_found", "reason_code": "unknown_topic"}
    if backend.has_guard(patient_id, _request_guard(topic["id"])):
        return {"status": "not_eligible", "reason_code": "already_requested"}
    patient = backend.get_resource(patient_id, "Patient", patient_id) or {}
    summary = settings.communication_requests.get("summary_template", "{topic}").format_map(
        _Fmt(topic=topic["label"], first_name=fhir.first_name(patient))
    )
    change = {"kind": "communication_request", "patient_id": patient_id, "topic_id": topic["id"]}
    return _ready(backend, data["patient_ref"], change, summary, settings, now)


def _procedure(settings: Settings, procedure_id: str) -> Optional[dict]:
    return next((p for p in settings.prior_authorization.get("procedures") or [] if p["id"] == procedure_id), None)


def _plan_label(settings: Settings, plan_id: str) -> str:
    return next((p.get("label") or p["id"] for p in settings.prior_authorization.get("plans") or [] if p["id"] == plan_id), plan_id)


def _case_guard(procedure_id: str) -> str:
    return f"Task#case#{procedure_id}"


def prepare_case(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    """A benefits case: a person follows up on a prior authorization check (module 04)."""
    patient_id = _session(backend, data["patient_ref"], now)
    if not patient_id:
        return dict(NO_SESSION)
    case = settings.prior_authorization.get("case") or {}
    procedure = _procedure(settings, data["procedure_id"])
    if not case or not procedure:
        return {"status": "not_found", "reason_code": "unknown_procedure"}
    if data["determination"] not in (case.get("offer_for") or []):
        return {"status": "not_eligible", "reason_code": "case_not_offered"}
    # The AVA passes the determination along, but it must be the one module 04's bridge
    # recorded for this session and procedure: a case can't rest on a model-supplied value.
    if backend.get_check(data["patient_ref"], procedure["id"], _epoch(now)) != data["determination"]:
        return {"status": "not_eligible", "reason_code": "no_matching_check"}
    if backend.has_guard(patient_id, _case_guard(procedure["id"])):
        return {"status": "not_eligible", "reason_code": "already_requested"}
    summary = (case.get("summary") or "{procedure}").format_map(_Fmt(procedure=procedure["label"]))
    change = {
        "kind": "case", "patient_id": patient_id, "procedure_id": procedure["id"],
        "determination": data["determination"],
        "plan_id": _plan_for(backend, patient_id, settings.prior_authorization),
    }
    if data.get("conversation_id"):
        change["conversation_id"] = data["conversation_id"]
    return _ready(backend, data["patient_ref"], change, summary, settings, now)


def record_coverage_check(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    """Module 04's bridge records what its agent decided, for prepare_case to check. Direct invocation only."""
    if not _session(backend, data["patient_ref"], now):
        return dict(NO_SESSION)
    if not _procedure(settings, data["procedure_id"]):
        return {"status": "not_found", "reason_code": "unknown_procedure"}
    expires = now + timedelta(minutes=settings.session_ttl_minutes)   # no longer than a session lasts
    backend.put_check(data["patient_ref"], data["procedure_id"], data["determination"], _epoch(expires))
    return {"status": "recorded"}


def correlation_key(confirmation_id: str) -> str:
    """What the connector's system stores to recognize a retried case: a hash of the
    confirmation ID, so a usable confirmation never leaves AWS."""
    return hashlib.sha256(f"careconnect-case:{confirmation_id}".encode()).hexdigest()[:32]


def _finish_external_case(backend: EhrBackend, settings: Settings, patient_id: str, task: dict) -> str:
    """With the connector on, open the case in its system for a committed Task, then keep the number on the
    Task. Runs only after the Task is written (so a rejected confirmation never opens a case), and again on
    a retry if the connector failed the first time. Only labels and IDs, never patient identifiers."""
    number = fhir.task_identifier(task, fhir.EXTERNAL_CASE_SYSTEM)
    if number or settings.case_sink is None:
        return number or task["id"]
    procedure_id = (task.get("focus") or {}).get("identifier", {}).get("value", "")
    procedure = _procedure(settings, procedure_id) or {"label": procedure_id}
    request = {
        "correlation_id": fhir.task_identifier(task, fhir.CORRELATION_SYSTEM),
        "case_label": settings.prior_authorization["case"].get("label", ""),
        "procedure": procedure["label"],
        "plan": _plan_label(settings, fhir.case_input(task, "plan")),
        "determination": fhir.case_input(task, "determination"),
    }
    if fhir.case_input(task, "conversation"):
        request["conversation_id"] = fhir.case_input(task, "conversation")
    number = settings.case_sink(request)        # raises if the connector fails: the caller retries
    backend.update_record(patient_id, fhir.add_external_case(task, number))
    return number


def _pending_case(backend: EhrBackend, patient_id: str, confirmation_id: str) -> Optional[dict]:
    """The Task a confirmation already created (a retry after the connector failed), else None."""
    key = correlation_key(confirmation_id)
    return next((t for t in backend.list_resources(patient_id, "Task")
                 if fhir.task_identifier(t, fhir.CORRELATION_SYSTEM) == key), None)


def confirm_change(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    # The EHR enforces confirmation itself, whichever flow or agent calls it.
    if data.get("patient_confirmed") is not True:
        return {"status": "rejected", "reason_code": "not_confirmed"}
    patient_ref = data["patient_ref"]
    patient_id = _session(backend, patient_ref, now)
    if not patient_id:
        return {"status": "rejected", "reason_code": "session_not_found"}
    change = backend.get_confirmation(data["confirmation_id"], patient_ref, _epoch(now))
    if not change:
        # Already committed by an earlier attempt whose record write didn't finish
        # (FHIR backends only)? Finish it and report the same record.
        record_id = backend.resume_change(data["confirmation_id"], patient_ref)
        if record_id:
            pending = _pending_case(backend, patient_id, data["confirmation_id"])
            if pending:
                return {"status": "applied", "record_id": _finish_external_case(backend, settings, patient_id, pending)}
            return {"status": "applied", "record_id": record_id}
        # A benefits case committed by an earlier attempt whose connector call failed? Open it now.
        pending = _pending_case(backend, patient_id, data["confirmation_id"])
        if pending:
            return {"status": "applied", "record_id": _finish_external_case(backend, settings, patient_id, pending)}
    if not change or change.get("patient_id") != patient_id:
        return {"status": "rejected", "reason_code": "invalid_confirmation"}

    guard: Optional[str] = None
    slot: Optional[tuple[str, str]] = None
    if change["kind"] == "medication_request":
        original = backend.get_resource(patient_id, "MedicationRequest", change["medication_id"])
        if not original:
            return {"status": "rejected", "reason_code": "medication_not_found"}
        resource = fhir.new_medication_request(patient_id, original, now)
        guard = f"MedicationRequest#{original['id']}"
    elif change["kind"] == "appointment":
        service = slots.find_service(settings.appointments, change["service_id"])
        if not service:
            return {"status": "rejected", "reason_code": "unknown_service"}
        start = slots.parse_utc(change["start_utc"])
        end = _utc(start + timedelta(minutes=service["duration_minutes"]))
        resource = fhir.new_appointment(patient_id, service, change["start_utc"], end)
        slot = (service["id"], change["start_utc"])
    elif change["kind"] == "case":
        procedure = _procedure(settings, change["procedure_id"])
        if not procedure:
            return {"status": "rejected", "reason_code": "unknown_procedure"}
        # The Task write consumes the confirmation and sets the per-procedure guard in one
        # step, so only one "yes" wins. With the connector on, the case opens in ServiceNow
        # only after that (below), and the Task keeps its number.
        resource = fhir.new_case_task(patient_id, settings.prior_authorization["case"].get("label", ""), procedure,
                                      change["determination"], now, plan_id=change.get("plan_id", ""),
                                      conversation_id=change.get("conversation_id", ""),
                                      correlation_id=correlation_key(data["confirmation_id"]))
        guard = _case_guard(procedure["id"])
    elif change["kind"] == "communication_request":
        topic = _topic(settings, change["topic_id"])
        if not topic:
            return {"status": "rejected", "reason_code": "unknown_topic"}
        resource = fhir.new_communication_request(patient_id, topic, settings.communication_requests.get("label", ""), now)
        guard = _request_guard(topic["id"])
    else:
        return {"status": "rejected", "reason_code": "invalid_confirmation"}

    try:
        backend.apply_change(data["confirmation_id"], patient_ref, _epoch(now), patient_id, resource, guard=guard, slot=slot)
    except ChangeRejected as rejected:
        return {"status": "rejected", "reason_code": rejected.reason_code}
    if change["kind"] == "case":
        return {"status": "applied", "record_id": _finish_external_case(backend, settings, patient_id, resource)}
    return {"status": "applied", "record_id": resource["id"]}


# --------------------------------------------------------------------------- follow-up grants
#
# Reminders (module 10) go out days after the conversation, long after the
# 60-minute patient_ref has expired. While the session is still live, module 10
# exchanges it for a follow-up grant that can do exactly one thing: return the
# first name, and a phone number for voice or SMS. Grants can't be used with
# any other operation. Module 10 stores only the grant ID.

def create_followup_grant(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    patient_id = _session(backend, data["patient_ref"], now)
    if not patient_id:
        return dict(NO_SESSION)
    grant_id = _token("fg_")
    expires = now + timedelta(days=settings.followup_grant_days)
    backend.put_grant(grant_id, patient_id, _epoch(expires))
    return {"status": "granted", "grant_id": grant_id, "expires_at": _utc(expires)}


def get_followup_contact(data: dict, backend: EhrBackend, settings: Settings, now: datetime) -> dict:
    patient_id = backend.get_grant(data["grant_id"], _epoch(now))
    patient = patient_id and backend.get_resource(patient_id, "Patient", patient_id)
    if not patient:
        return {"status": "not_found", "reason_code": "grant_not_found"}
    result = {"status": "ok", "first_name": fhir.first_name(patient)}
    if data["channel"] in ("voice", "sms"):
        phone = fhir.phone(patient)
        if not phone:
            return {"status": "not_found", "reason_code": "no_address"}
        result["address"] = phone
    return result


READ_OPERATIONS: dict[str, Any] = {
    "verify_patient": verify_patient,
    "get_patient_context": get_patient_context,
    "list_active_medications": list_active_medications,
    "list_available_slots": list_available_slots,
    "list_diagnostic_reports": list_diagnostic_reports,
    "get_coverage_summary": get_coverage_summary,
    "get_coverage_facts_v2": get_coverage_facts_v2,
    "get_coverage_facts_for_subject": get_coverage_facts_for_subject,
}

WRITE_OPERATIONS: dict[str, Any] = {
    "prepare_medication_request": prepare_medication_request,
    "prepare_appointment": prepare_appointment,
    "prepare_case": prepare_case,
    "prepare_communication_request": prepare_communication_request,
    "confirm_change": confirm_change,
    "record_coverage_check": record_coverage_check,
}

# Served only to AWS callers that invoke the function directly (module 04's bridge).
# The HTTPS API (web_services transport) refuses them, and no data action exposes them.
DIRECT_ONLY_OPERATIONS = frozenset({"get_coverage_summary", "get_coverage_facts_v2", "get_coverage_facts_for_subject", "record_coverage_check"})

# Served only by the follow-up function, which AWS callers invoke directly.
# Never exposed as Genesys data actions or through the HTTPS API.
FOLLOWUP_OPERATIONS: dict[str, Any] = {
    "create_followup_grant": create_followup_grant,
    "get_followup_contact": get_followup_contact,
}
