"""No patient data in logs, at unit level (requirements 6.1, 6.4; eval E14).

Runs every operation, including failures and invalid input, and checks that
no synthetic patient value appears anywhere in what the module writes to
stdout (which Lambda sends to CloudWatch Logs).
"""

from __future__ import annotations

import json

import pytest

from conftest import NOW, sensitive_tokens, tag
from ehr import handler, operations

ALL = {**operations.READ_OPERATIONS, **operations.WRITE_OPERATIONS}
REPORT_TEXT = "Synthetic report name"


def run(backend, settings, operation, payload):
    try:
        return handler.dispatch({"operation": operation, "input": payload}, ALL, backend, settings, NOW)
    except Exception:  # noqa: BLE001 - failures must not log patient data either
        return None


def test_no_patient_values_in_logs(backend, settings, capsys):
    run(backend, settings, "verify_patient", {"family_name": "Testerson", "birth_date": "1970-05-06"})
    run(backend, settings, "verify_patient", {"family_name": "Testerson", "birth_date": "1970-05-06", "postal_code": "99999"})
    run(backend, settings, "verify_patient", {"family_name": "Testerson", "birth_date": "05/06/1970"})
    matched = run(backend, settings, "verify_patient", {"family_name": "Testerson", "birth_date": "1970-05-06", "postal_code": "01906"})
    ref = matched["patient_ref"]
    run(backend, settings, "get_patient_context", {"patient_ref": ref})
    run(backend, settings, "list_active_medications", {"patient_ref": ref})
    slots = run(backend, settings, "list_available_slots", {"patient_ref": ref, "service_id": "visit"})
    for medication_id in ("m-lisinopril", "m-oxy", "m-old"):
        ready = run(backend, settings, "prepare_medication_request", {"patient_ref": ref, "medication_id": medication_id})
        if ready and ready.get("confirmation_id"):
            run(backend, settings, "confirm_change", {"patient_ref": ref, "confirmation_id": ready["confirmation_id"], "patient_confirmed": True})
    appointment = run(backend, settings, "prepare_appointment", {"patient_ref": ref, "slot_id": slots["slots"][0]["slot_id"]})
    run(backend, settings, "confirm_change", {"patient_ref": ref, "confirmation_id": appointment["confirmation_id"], "patient_confirmed": False})

    # Report status and follow-up requests: report names and topic labels stay out of the logs.
    settings.diagnostic_reports = {"categories": ["CAT-A"], "ready_statuses": ["final"], "pending_statuses": ["registered"]}
    settings.communication_requests = {"label": "Request", "topics": [{"id": "topic_one", "label": REPORT_TEXT}],
                                       "summary_template": "{topic} for {first_name}"}
    backend.write_records("p-001", [tag({
        "resourceType": "DiagnosticReport", "id": "r-1", "status": "final", "issued": "2026-10-20T09:00:00Z",
        "category": [{"coding": [{"code": "CAT-A"}]}], "code": {"text": REPORT_TEXT},
        "subject": {"reference": "Patient/p-001"},
    })])
    run(backend, settings, "list_diagnostic_reports", {"patient_ref": ref})
    request = run(backend, settings, "prepare_communication_request", {"patient_ref": ref, "topic_id": "topic_one"})
    run(backend, settings, "confirm_change", {"patient_ref": ref, "confirmation_id": request["confirmation_id"], "patient_confirmed": True})
    run(backend, settings, "prepare_communication_request", {"patient_ref": ref, "topic_id": "topic_one"})

    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) >= 16
    records = [json.loads(line) for line in lines]  # every line is structured JSON
    assert all(r["module"] == "08-ehr-data" and "operation" in r for r in records)
    text = "\n".join(lines).casefold()
    leaked = [t for t in sensitive_tokens() + [REPORT_TEXT] if t.casefold() in text]
    assert leaked == []


@pytest.mark.parametrize("field", ["family_name", "birth_date"])
def test_records_carry_only_safe_fields(backend, settings, capsys, field):
    run(backend, settings, "verify_patient", {"family_name": "Testerson", "birth_date": "1970-05-06"})
    record = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert field not in record
    assert set(record) <= {"timestamp", "level", "event", "module", "operation", "outcome", "reason_code",
                           "patient_ref", "duration_ms", "error_type", "dropped_fields"}
