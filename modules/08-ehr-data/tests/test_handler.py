"""Lambda entry points: routing, validation, output filtering (requirements 1.2, 5.4, 5.5)."""

from __future__ import annotations

import pytest

from conftest import NOW
from ehr import handler, operations
from ehr.backends import factory
from ehr.backends.dynamodb import DynamoDbBackend
from ehr.backends.fhir import FhirBackend
from careconnect_lib.contracts import InvalidInput
from fhir_double import BASE_URL


def call(backend, settings, operation, payload, allowed=None):
    allowed = allowed if allowed is not None else {**operations.READ_OPERATIONS, **operations.WRITE_OPERATIONS}
    return handler.dispatch({"operation": operation, "input": payload}, allowed, backend, settings, NOW)


def test_wrapped_and_flat_events(backend, settings):
    wrapped = call(backend, settings, "verify_patient", {"family_name": "Nobody", "birth_date": "1970-01-01"})
    flat = handler.dispatch({"operation": "verify_patient", "family_name": "Nobody", "birth_date": "1970-01-01"},
                            operations.READ_OPERATIONS, backend, settings, NOW)
    assert wrapped == flat == {"status": "not_found", "reason_code": "not_found", "needs_disambiguation": False}


def test_read_function_refuses_write_operations(backend, settings):
    with pytest.raises(handler.UnknownOperation):
        call(backend, settings, "confirm_change",
             {"patient_ref": "pr_" + "a" * 32, "confirmation_id": "cf_" + "b" * 32, "patient_confirmed": True},
             allowed=operations.READ_OPERATIONS)


def test_write_function_refuses_read_operations(backend, settings):
    with pytest.raises(handler.UnknownOperation):
        call(backend, settings, "verify_patient", {}, allowed=operations.WRITE_OPERATIONS)


@pytest.mark.parametrize("event", [
    None, {}, {"operation": 3}, {"operation": "verify_patient", "input": "x"},
])
def test_malformed_events(backend, settings, event):
    with pytest.raises(InvalidInput):
        handler.dispatch(event, operations.READ_OPERATIONS, backend, settings, NOW)


def test_invalid_input_never_reaches_backend(settings):  # 5.4
    class Exploding:
        def __getattr__(self, name):
            raise AssertionError("backend was called")

    with pytest.raises(InvalidInput) as raised:
        handler.dispatch({"operation": "verify_patient", "input": {"family_name": "X", "birth_date": "06/05/1970"}},
                         operations.READ_OPERATIONS, Exploding(), settings, NOW)
    assert "06/05/1970" not in str(raised.value)  # messages name the rule, never the value


def test_outputs_filtered_to_schema(backend, settings, monkeypatch):  # 5.5
    def leaky(data, backend, settings, now):
        return {"status": "not_found", "reason_code": "not_found", "needs_disambiguation": False, "birth_date": "1970-05-06"}

    result = handler.dispatch({"operation": "verify_patient", "input": {}}, {"verify_patient": leaky}, backend, settings, NOW)
    assert "birth_date" not in result


def test_entry_points_use_environment(backend, lambda_env, fhir_server, monkeypatch):
    handler._runtime.cache_clear()
    if isinstance(backend, FhirBackend):
        # Same records in the in-memory FHIR server; the handler builds its own client from env.
        monkeypatch.setenv("EHR_BACKEND", "external_fhir")
        monkeypatch.setenv("FHIR_BASE_URL", BASE_URL)
        real = factory.make_backend
        monkeypatch.setattr(handler, "make_backend", lambda *a, **kw: real(*a, transport=fhir_server, **kw))
    monkeypatch.setattr(handler, "datetime", type("FixedNow", (), {"now": staticmethod(lambda tz=None: NOW)}))
    result = handler.read_handler({"operation": "verify_patient",
                                   "input": {"family_name": "Testerson", "birth_date": "1970-05-06", "postal_code": "01906"}})
    assert result["status"] == "matched"
    ready = handler.write_handler({"operation": "prepare_medication_request",
                                   "input": {"patient_ref": result["patient_ref"], "medication_id": "m-lisinopril"}})
    assert ready["status"] == "ready"
    handler._runtime.cache_clear()


@pytest.mark.parametrize("kind", ["dynamodb", "healthlake", "external_fhir"])
def test_runtime_selects_backend_from_environment(lambda_env, aws_env, monkeypatch, kind):
    handler._runtime.cache_clear()
    monkeypatch.setenv("EHR_BACKEND", kind)
    monkeypatch.setenv("FHIR_BASE_URL", "" if kind == "dynamodb" else BASE_URL)
    monkeypatch.setenv("FHIR_ID_PREFIX", "cc-demo-")
    backend, _ = handler._runtime()
    handler._runtime.cache_clear()
    if kind == "dynamodb":
        assert isinstance(backend, DynamoDbBackend)
    else:
        assert isinstance(backend, FhirBackend)
        # The ID prefix only applies on shared external servers.
        assert backend.id_prefix == ("cc-demo-" if kind == "external_fhir" else "")


def test_runtime_external_without_base_url_fails(lambda_env, aws_env, monkeypatch):
    handler._runtime.cache_clear()
    monkeypatch.setenv("EHR_BACKEND", "external_fhir")
    with pytest.raises(ValueError):
        handler._runtime()
    handler._runtime.cache_clear()


# ------------------------------------------------------------------ HTTPS events (web_services transport)

import base64  # noqa: E402
import json  # noqa: E402

KEY = "k" * 48  # test value only


def http_event(body, key=KEY, b64=False):
    raw = json.dumps(body) if not isinstance(body, str) else body
    return {
        "version": "2.0", "routeKey": "POST /read", "requestContext": {"http": {"method": "POST"}},
        "headers": {"X-CareConnect-Key": key} if key is not None else {},
        "body": base64.b64encode(raw.encode()).decode() if b64 else raw,
        "isBase64Encoded": b64,
    }


@pytest.fixture
def api_key(monkeypatch):
    monkeypatch.setattr(handler, "_expected_api_key", lambda: KEY)


def test_http_with_valid_key_runs_operation(backend, settings, api_key):
    event = http_event({"operation": "verify_patient", "input": {"family_name": "Nobody", "birth_date": "1970-01-01"}})
    response = handler.handle_http(event, operations.READ_OPERATIONS, backend=backend, settings=settings, now=NOW)
    assert response["statusCode"] == 200
    assert json.loads(response["body"])["status"] == "not_found"


def test_http_base64_body(backend, settings, api_key):
    event = http_event({"operation": "verify_patient", "input": {"family_name": "Nobody", "birth_date": "1970-01-01"}}, b64=True)
    assert handler.handle_http(event, operations.READ_OPERATIONS, backend=backend, settings=settings, now=NOW)["statusCode"] == 200


@pytest.mark.parametrize("key", [None, "", "wrong-key", KEY[:-1]])
def test_http_rejects_missing_or_wrong_key(settings, api_key, key):
    class Exploding:
        def __getattr__(self, name):
            raise AssertionError("backend was called")

    event = http_event({"operation": "verify_patient", "input": {}}, key=key)
    response = handler.handle_http(event, operations.READ_OPERATIONS, backend=Exploding(), settings=settings, now=NOW)
    assert response["statusCode"] == 401


def test_http_invalid_input_is_400_without_values(settings, api_key, backend):
    event = http_event({"operation": "verify_patient", "input": {"family_name": "X", "birth_date": "06/05/1970"}})
    response = handler.handle_http(event, operations.READ_OPERATIONS, backend=backend, settings=settings, now=NOW)
    assert response["statusCode"] == 400
    assert "06/05/1970" not in response["body"]


def test_http_bad_json_is_400(settings, api_key, backend):
    response = handler.handle_http(http_event("{not json"), operations.READ_OPERATIONS, backend=backend, settings=settings, now=NOW)
    assert response["statusCode"] == 400


def test_http_write_route_refuses_reads(settings, api_key, backend):
    event = http_event({"operation": "verify_patient", "input": {}})
    response = handler.handle_http(event, operations.WRITE_OPERATIONS, backend=backend, settings=settings, now=NOW)
    assert response["statusCode"] == 400


def test_http_internal_error_hides_details(settings, api_key, backend):
    def broken(*args):
        raise RuntimeError("table careconnect-x not found")

    event = http_event({"operation": "verify_patient", "input": {}})
    response = handler.handle_http(event, {"verify_patient": broken}, backend=backend, settings=settings, now=NOW)
    assert response == {"statusCode": 500, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"error": "internal error"})}


def test_api_key_comes_from_secrets_manager(monkeypatch, aws_env):
    import boto3

    sm = boto3.client("secretsmanager", region_name="us-east-1")
    arn = sm.create_secret(Name="careconnect/test/08-ehr-api-key", SecretString=KEY)["ARN"]
    monkeypatch.setenv("EHR_API_KEY_SECRET_ARN", arn)
    handler._api_key_cache.update(value=None, loaded_at=0.0)
    assert handler._expected_api_key() == KEY
    handler._api_key_cache.update(value=None, loaded_at=0.0)
