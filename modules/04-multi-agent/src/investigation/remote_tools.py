"""The investigator's tools over MCP: the four read tools through an AgentCore Gateway, the submit tool in-process.
A drop-in for LocalToolSet (the loop calls execute(), and reads trace and submitted). Each read call is one MCP tools/call to the
gateway, signed with SigV4 by the investigator's role, with the task ID in the x-careconnect-task header. The header is set here, in
code: the model chooses only the tool name and its arguments, and never sees or sets the task, the patient or the scope. The
connector (connector.py) rebuilds the scope from that task ID and enforces it.
Anything that isn't a clean answer (a network error, an MCP error, a reply that isn't the connector's shape, a result that fails the
tool's output schema) is a refusal, so the loop stops and hands back nothing partial. submit_evidence_packet never leaves the
process: the packet is checked here, by the same code as before.
UNTESTED against a real gateway: tests drive it over an in-process transport into the connector.
"""
from __future__ import annotations
import json
import re
from typing import Any, Callable, Optional
from careconnect_lib.contracts import InvalidInput, validate
from .documents import DocumentStore
from .index import PassageIndex
from .schemas import schema
from .connector import TASK_HEADER
from .tools import ALL_TOOLS, READ_TOOLS, LocalToolSet, ScopeContext, ToolDenied
_CODE = re.compile(r"^[a-z_]{1,40}$")
TARGET_NAME = "documents"                # the gateway target's name; the gateway calls the tool "documents___<tool>"
# (payload, headers) -> the JSON-RPC reply as a dict. Raises on transport failure.
Transport = Callable[[dict, dict], dict]
class RemoteToolSet:
    def __init__(self, scope: ScopeContext, transport: Transport, documents: DocumentStore, index: PassageIndex):
        self.scope, self.transport = scope, transport
        # The submit tool runs here; it needs nothing from documents or the index, but LocalToolSet takes them.
        self._local = LocalToolSet(scope, documents, index)
        self.trace: list[dict] = []
        self._ids = 0
    @property
    def submitted(self) -> Optional[dict]:
        return self._local.submitted
    def reopen_submit(self) -> None:
        self._local.reopen_submit()
    def execute(self, name: str, arguments: Any) -> dict:
        if name not in READ_TOOLS:
            if name in ALL_TOOLS and self.submitted is None:
                try:
                    return self._local.execute(name, arguments)       # submit_evidence_packet: checked in-process, as before
                finally:
                    self.trace.append(self._local.trace[-1])         # the refusal's detail, when there is one, comes with it
            code = "already_submitted" if name in ALL_TOOLS else "unknown_tool"
            self.trace.append({"tool": name if name in ALL_TOOLS else "unknown", "outcome": "denied", "code": code})
            raise ToolDenied(code)
        if self.submitted is not None:
            self.trace.append({"tool": name, "outcome": "denied", "code": "already_submitted"})
            raise ToolDenied("already_submitted")
        reply = self._call(name, arguments)
        if "denied" in reply:
            code = reply["denied"] if isinstance(reply["denied"], str) and _CODE.match(reply["denied"]) else "connector_error"
            return self._refuse(name, code)
        if "result" not in reply:
            return self._refuse(name, "connector_error")
        try:
            validate(schema(f"{name}.output"), reply["result"])         # only declared fields reach the model, as in-process
        except InvalidInput:
            return self._refuse(name, "connector_error")
        entry = reply.get("trace")
        if name == "read_document_passages":
            # Which passages were read decides what may be cited, so it comes from the checked result, not the connector's word.
            result = reply["result"]
            entry = {"tool": name, "outcome": "ok",
                     "passages": [f"{result['document_alias']}:{result['version']}:{p['passage_id']}" for p in result["passages"]]}
        elif not isinstance(entry, dict) or entry.get("tool") != name or entry.get("outcome") != "ok":
            return self._refuse(name, "connector_error")
        self.trace.append(entry)
        return reply["result"]
    def _refuse(self, name: str, code: str):
        self.trace.append({"tool": name, "outcome": "denied", "code": code})
        raise ToolDenied(code)
    def _call(self, name: str, arguments: Any) -> dict:
        self._ids += 1
        payload = {"jsonrpc": "2.0", "id": self._ids, "method": "tools/call",
                   "params": {"name": f"{TARGET_NAME}___{name}", "arguments": arguments if isinstance(arguments, dict) else {}}}
        try:
            rpc = self.transport(payload, {TASK_HEADER: self.scope.task_id})
        except Exception:     # noqa: BLE001 - any failure is a refusal; nothing from it is kept
            return {}
        result = rpc.get("result") if isinstance(rpc, dict) else None
        if not isinstance(result, dict) or result.get("isError"):
            return {}
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        for block in result.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text":
                try:
                    parsed = json.loads(block.get("text") or "")
                except ValueError:
                    return {}
                return parsed if isinstance(parsed, dict) else {}
        return {}
def sigv4_transport(gateway_url: str, timeout: float = 20.0) -> Transport:
    """POST JSON-RPC to the gateway's MCP endpoint, signed with SigV4 for bedrock-agentcore. Handles a JSON or an SSE reply."""
    import urllib.request
    def send(payload: dict, headers: dict) -> dict:
        import boto3
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest
        session = boto3.session.Session()
        body = json.dumps(payload).encode()
        request = AWSRequest(method="POST", url=gateway_url, data=body, headers={
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers})
        SigV4Auth(session.get_credentials().get_frozen_credentials(), "bedrock-agentcore", session.region_name).add_auth(request)
        http = urllib.request.Request(gateway_url, data=body, headers=dict(request.headers.items()), method="POST")
        with urllib.request.urlopen(http, timeout=timeout) as response:  # nosec B310 - fixed https URL from configuration
            raw = response.read().decode("utf-8")
        if raw.lstrip().startswith("{"):
            return json.loads(raw)
        for line in raw.splitlines():                                    # text/event-stream: take the first data line
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
        raise ValueError("no JSON-RPC reply")
    return send
