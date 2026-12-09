"""The A2A server: an a2a-sdk AgentExecutor served by bedrock-agentcore's serve_a2a.

    POST /                              A2A JSON-RPC (message/send)
    GET  /.well-known/agent-card.json   the agent card
    GET  /ping                          AgentCore health check

**This is where the two agents meet.** The caller (module 04's bridge today,
the Genesys AVA itself once native A2A ships) sends one message with one
DataPart. The agent replies with one message with one DataPart: the
pa_result, or {"error": "invalid_input"}. No task state is kept, because each
check is a single request and answer.

AgentCore Runtime fronts this with IAM (SigV4) inbound auth, so only
principals allowed bedrock-agentcore:InvokeAgentRuntime on this runtime can call it.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.types import AgentCapabilities, AgentCard, AgentSkill, DataPart, Part
from a2a.utils import new_agent_parts_message

from careconnect_lib import logs

from . import core

A2A_PORT = 9000  # AgentCore Runtime's fixed port for the A2A protocol
JSON = "application/json"


def single_data_part(message: Any) -> Any:
    """The one DataPart's data, or None when the message isn't exactly one DataPart."""
    parts = list(getattr(message, "parts", None) or [])
    if len(parts) != 1:
        return None
    part = getattr(parts[0], "root", parts[0])
    return part.data if isinstance(part, DataPart) else None


class PriorAuthorizationExecutor(AgentExecutor):
    def __init__(self, handle: Callable[[Any], dict] = core.handle):
        self._handle = handle

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        payload = single_data_part(context.message)
        if payload is None:
            logs.warning("pa_check", outcome="invalid_input", reason_code="not_one_data_part")
            result = {"error": "invalid_input"}
        else:
            # boto3 calls block; keep the event loop free for health checks.
            result = await asyncio.to_thread(self._handle, payload)
        await event_queue.enqueue_event(
            new_agent_parts_message([Part(root=DataPart(data=result))], context_id=context.context_id))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        # Checks finish in a few seconds and keep no state, so there's nothing to cancel.
        return None


def agent_card(cfg: dict) -> AgentCard:
    """Name, description and skill come from the scenario. serve_a2a sets the URL from AGENTCORE_RUNTIME_URL."""
    agent = cfg["agent"]
    return AgentCard(
        name=agent["name"],
        description=agent["description"],
        url=f"http://localhost:{A2A_PORT}/",
        version=cfg.get("version", "1.0.0"),
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=[JSON],
        default_output_modes=[JSON],
        skills=[AgentSkill(id="prior_authorization_check", name=agent["skill"], description=agent["description"],
                           tags=["prior-authorization", "demo"], input_modes=[JSON], output_modes=[JSON])],
    )


def serve() -> None:
    from bedrock_agentcore.runtime import serve_a2a

    # Bind every interface explicitly: serve_a2a only does that when it detects
    # Docker, and a code-zip runtime may not look like one.
    serve_a2a(PriorAuthorizationExecutor(), agent_card(core.cached_config()), port=A2A_PORT, host="0.0.0.0")  # nosec B104
