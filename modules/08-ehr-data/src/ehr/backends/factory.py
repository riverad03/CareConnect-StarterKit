"""Build the configured EHR backend (ehr.backend in the parameters file)."""

from __future__ import annotations

from typing import Any, Optional

from ..fhir_client import FhirClient, HealthLakeTransport, HttpTransport
from .dynamodb import DynamoDbBackend
from .fhir import FhirBackend

BACKENDS = ("dynamodb", "healthlake", "external_fhir")


def make_backend(kind: str, table: str, dynamodb_client: Any = None, base_url: Optional[str] = None,
                 id_prefix: str = "", region: Optional[str] = None, token_secret_arn: Optional[str] = None,
                 transport: Any = None):
    """DynamoDB alone, or a FHIR store for records with DynamoDB for control state."""
    control = DynamoDbBackend(table, dynamodb_client)
    if kind == "dynamodb":
        return control
    if kind not in BACKENDS:
        raise ValueError(f"unknown EHR backend '{kind}'")
    if not base_url:
        raise ValueError(f"EHR backend '{kind}' needs a FHIR base URL")
    if transport is None:
        if kind == "healthlake":
            if not region:
                import boto3

                region = boto3.session.Session().region_name
            transport = HealthLakeTransport(region)
        else:
            transport = HttpTransport(token_secret_arn)
    return FhirBackend(control, FhirClient(base_url, transport), id_prefix=id_prefix if kind == "external_fhir" else "")
