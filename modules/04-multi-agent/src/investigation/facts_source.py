"""The recheck's source of current structured facts: module 08's get_coverage_facts_for_subject.
The recheck runs after the patient's session has expired, so it can't use patient_ref. It names the patient by the opaque
subject_key module 08 gave out earlier. Anything unexpected (a failed call, a not_found, a reply that doesn't match the
contract, a different subject_key) is "can't read it", and the recheck then fails closed rather than guessing.
"""
from __future__ import annotations
import json
from typing import Any, Callable, Optional
from careconnect_lib import logs
from careconnect_lib.contracts import InvalidInput, validate
from .pipeline import CurrentFacts
from .schemas import schema
Invoke = Callable[[dict], dict]
class Module08Facts:
    def __init__(self, invoke: Invoke):
        """invoke: sends one {operation, input} payload to module 08's read function and returns the decoded reply."""
        self.invoke = invoke
    def current(self, subject_key: str) -> Optional[CurrentFacts]:
        try:
            reply = self.invoke({"operation": "get_coverage_facts_for_subject", "input": {"subject_key": subject_key}})
        except Exception as exc:                                               # any failure means "can't read it"
            logs.warning("investigation_facts", outcome="error", error_type=type(exc).__name__)
            return None
        if not isinstance(reply, dict) or reply.get("status") != "ok":
            logs.info("investigation_facts", outcome="not_found", reason_code=str((reply or {}).get("reason_code", "unknown"))[:40] if isinstance(reply, dict) else "unknown")
            return None
        try:
            validate(schema("coverage_facts_reply"), reply)
        except (InvalidInput, KeyError, FileNotFoundError):
            logs.warning("investigation_facts", outcome="invalid_reply")
            return None
        if reply["subject_key"] != subject_key:                                  # a reply about someone else is never used
            logs.warning("investigation_facts", outcome="wrong_subject")
            return None
        return CurrentFacts(subject_key=reply["subject_key"], plan_id=reply["plan_id"], facts=reply["facts"])
def lambda_invoke(function_name: str, client: Any = None) -> Invoke:
    """An Invoke over a direct Lambda call (module 08's read function)."""
    def invoke(payload: dict) -> dict:
        nonlocal client
        if client is None:
            import boto3
            client = boto3.client("lambda")
        response = client.invoke(FunctionName=function_name, Payload=json.dumps(payload).encode())
        if response.get("FunctionError"):
            raise RuntimeError("module 08 read failed")
        return json.loads(response["Payload"].read())
    return invoke
