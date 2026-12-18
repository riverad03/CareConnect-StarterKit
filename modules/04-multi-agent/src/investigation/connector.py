"""The document connector behind the AgentCore Gateway (MCP) target: the four read tools, served by a Lambda.
This is where the patient scope is enforced when the investigator reaches documents over MCP instead of in-process. The gateway
carries only what the model chose (the tool name and its arguments), plus one header the investigator's code adds:
    x-careconnect-task   the task ID. Set by remote_tools.py, never by the model (the model can't set headers).
From that ID alone the connector rebuilds the scope the in-process tools use: the stored task names the patient (subject_key), the
criterion and the rules version, and the pinned scenario config names the allowed source types. Then it runs the same LocalToolSet,
so aliases, cursors, refusals and output limits are identical. It refuses, with the same uniform answer, when:
    the header is missing or isn't a task ID, the task doesn't exist, the task isn't INVESTIGATING (only a running investigation may
    read), its rules version isn't the deployed one, the criterion isn't in the scenario, the call comes from another gateway, or the
    tool isn't one of the four read tools (submit_evidence_packet never crosses the gateway).
The reply is {"result": ...} or {"denied": code}, plus "trace": the same ID-only entry the in-process tools record. No text is logged.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional
from careconnect_lib import logs
from . import observability  # noqa: F401  (registers the investigation log fields)
from .documents import DocumentStore
from .index import PassageIndex
from .store import TaskStore
from .tools import READ_TOOLS, LocalToolSet, ScopeContext, ToolDenied
TASK_HEADER = "x-careconnect-task"
TARGET_DELIMITER = "___"                 # the gateway names a tool "<target>___<tool>"
_TASK = re.compile(r"^tsk_[A-Za-z0-9_-]{32}$")
@dataclass
class ConnectorDeps:
    store: TaskStore
    documents: DocumentStore
    index: PassageIndex
    criteria: list[dict]                 # the scenario's investigation.criteria, from the pinned config
    policy_version: str
    gateway_id: str = ""                 # when set, calls from any other gateway are refused
    screen: Any = None                   # the evidence guardrail's verdict on one text (GovernedModel.screen)
def _custom(context: Any) -> dict:
    client = getattr(context, "client_context", None)
    custom = getattr(client, "custom", None) if client is not None else None
    return custom if isinstance(custom, dict) else {}
def _header(custom: dict) -> str:
    headers = custom.get("bedrockAgentCorePropagatedHeaders") or {}
    if isinstance(headers, str):                 # JSON_STRING encoding
        import json
        try:
            headers = json.loads(headers)
        except ValueError:
            return ""
    if not isinstance(headers, dict):
        return ""
    value = {str(k).lower(): v for k, v in headers.items()}.get(TASK_HEADER, "")
    return value if isinstance(value, str) else ""
def _tool(custom: dict) -> str:
    name = custom.get("bedrockAgentCoreToolName")
    if not isinstance(name, str):
        return ""
    return name.split(TARGET_DELIMITER, 1)[1] if TARGET_DELIMITER in name else name
def _deny(code: str, tool: str = "unknown", task_id: Optional[str] = None) -> dict:
    logs.warning("investigation_connector", outcome="denied", reason_code=code, tool_name=tool, task_id=task_id)
    return {"denied": code, "trace": {"tool": tool, "outcome": "denied", "code": code}}
def handle(event: Any, context: Any, deps: ConnectorDeps) -> dict:
    """One MCP tool call from the gateway. Never raises for a bad call; the answer is always a dict."""
    custom = _custom(context)
    tool = _tool(custom)
    shown = tool if tool in READ_TOOLS else "unknown"
    if deps.gateway_id and custom.get("bedrockAgentCoreGatewayId") != deps.gateway_id:
        return _deny("not_available", shown)
    task_id = _header(custom)
    if not _TASK.match(task_id):
        return _deny("not_available", shown)
    task_ref = task_id
    if tool not in READ_TOOLS:
        return _deny("unknown_tool", shown, task_ref)
    task = deps.store.get(task_id)
    if task is None or task.state != "INVESTIGATING" or task.policy_version != deps.policy_version:
        return _deny("not_available", shown, task_ref)            # one answer for "no such task", "not running" and "other rules"
    criterion = next((c for c in deps.criteria if c["id"] == task.criterion_id and c["procedure_id"] == task.procedure_id
                      and c["plan_id"] == task.plan_id), None)
    if criterion is None:
        return _deny("not_available", shown, task_ref)
    scope = ScopeContext(task.tenant, task.subject_key, task.task_id, task.procedure_id, task.criterion_id, task.policy_version,
                         tuple(criterion["source_types"]))
    tools = LocalToolSet(scope, deps.documents, deps.index, screen=deps.screen)
    try:
        result = tools.execute(tool, event if isinstance(event, dict) else None)
    except ToolDenied as denied:
        return {"denied": denied.code, "trace": tools.trace[-1]}
    logs.info("investigation_connector", outcome="ok", tool_name=tool, task_id=task_ref)
    return {"result": result, "trace": tools.trace[-1]}
def deps_from_env() -> ConnectorDeps:
    from careconnect_lib import config as env
    from .documents import S3DocumentStore
    from .index import DynamoPassageIndex
    from .runtime_app import load_investigation_config
    from .store import DynamoTaskStore
    table, bucket = env.get("INVESTIGATION_TABLE"), env.get("INVESTIGATION_BUCKET")
    criteria, version = load_investigation_config()
    from careconnect_lib.bedrock import GovernedModel
    return ConnectorDeps(store=DynamoTaskStore(table), documents=S3DocumentStore(bucket), index=DynamoPassageIndex(table),
                         criteria=criteria, policy_version=version, gateway_id=env.get("INVESTIGATION_GATEWAY_ID", ""),
                         screen=GovernedModel.from_env().screen)
