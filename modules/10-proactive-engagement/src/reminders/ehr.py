"""Module 08's follow-up grant operations, called directly with Lambda Invoke (never through Genesys Cloud).

Module 10 holds only the grant ID. Module 08 decides what a grant can return:
the first name, and a phone number for voice and SMS.
"""

from __future__ import annotations

import json
from typing import Any, Callable

Invoke = Callable[[str, dict], dict]


class EhrError(RuntimeError):
    """Module 08's function failed. Holds only the operation name."""

    def __init__(self, operation: str):
        super().__init__(f"EHR {operation} failed")
        self.operation = operation


def lambda_invoker(client: Any = None) -> Invoke:
    if client is None:
        import boto3

        client = boto3.client("lambda")

    def invoke(function: str, payload: dict) -> dict:
        response = client.invoke(FunctionName=function, Payload=json.dumps(payload).encode())
        body = json.loads(response["Payload"].read() or b"{}")
        if response.get("FunctionError"):
            raise EhrError(payload.get("operation", "invoke"))
        return body

    return invoke


class FollowupGrants:
    def __init__(self, function: str, invoke: Invoke):
        self.function = function
        self._invoke = invoke

    def create(self, patient_ref: str) -> dict:
        return self._invoke(self.function, {"operation": "create_followup_grant", "input": {"patient_ref": patient_ref}})

    def contact(self, grant_id: str, channel: str) -> dict:
        return self._invoke(self.function, {"operation": "get_followup_contact",
                                            "input": {"grant_id": grant_id, "channel": channel}})
