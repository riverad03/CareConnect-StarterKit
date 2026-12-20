"""Lambda entry points for the Step Functions tasks (one function per task, one role per function).
    advance_handler        Advance        run the automatic steps
    register_wait_handler  WaitForReview  keep the wait token (invoked with .waitForTaskToken)
    resume_handler         Resume         apply a decision, recheck, send the unchanged request to the specialist
    expire_handler         Expire         the wait ran out
    chat_end_handler       (EventBridge)  the patient's chat ended: open the workitem if its review is still open
    handoff_handler        (the bridge)   a needs_person answer: move the chat to the review queue if the AVA didn't hand off
Events carry a task ID (and, for the wait, the wait token) and nothing else. Return values carry a task ID and a state name.
Built on first use, so importing this file needs no AWS settings.
"""
from functools import lru_cache
from careconnect_lib import config, logs
from investigation import wiring
@lru_cache(maxsize=1)
def _built():
    return wiring.build()
def advance_handler(event, context=None):
    return _built().workflow.advance(event)
def register_wait_handler(event, context=None):
    return _built().workflow.register_wait(event)
def resume_handler(event, context=None):
    return _built().workflow.resume(event)
def expire_handler(event, context=None):
    return _built().workflow.expire(event)

def chat_end_handler(event, context=None):
    """The EventBridge rule's target. The event is {conversation_id} (the rule trims everything else away)."""
    return _built().workflow.chat_ended(event)
class RedTeamDisabled(RuntimeError):
    """The E10 entry point was called while ai.red_team_entry_points is off."""
@lru_cache(maxsize=1)
def _handoff():
    import boto3
    from careconnect_lib.genesys import GenesysClient
    from investigation.conversations import DynamoLinks
    from investigation.handoff import Handoff, HandoffSettings
    ssm = boto3.client("ssm")
    settings = HandoffSettings(queue_key=config.get("ESCALATION_QUEUE_KEY", ""), queue_ids_parameter=config.get("ESCALATION_QUEUE_IDS_PARAMETER", ""),
                               category=config.get("INVESTIGATION_HANDOFF_CATEGORY", ""), grace_seconds=int(config.get("INVESTIGATION_HANDOFF_GRACE_SECONDS", "25")))
    return Handoff(settings, GenesysClient(config.get("GENESYS_REGION"), config.get("GENESYS_SECRET_ARN")), DynamoLinks(config.get("INVESTIGATION_TABLE")),
                   lambda name: ssm.get_parameter(Name=name)["Parameter"]["Value"])
def handoff_handler(event, context=None):
    """The bridge's asynchronous call: move a needs_person chat to the review queue if the AVA didn't hand off (investigation/handoff.py)."""
    return {"outcome": _handoff().run(event)}
def red_team_handler(event, context=None):
    """E10: text where a document's text would be, through the real prompt and guardrail path. Off unless the parameter is on."""
    if config.get("RED_TEAM_ENABLED", "false").strip().lower() != "true":
        logs.warning("investigation_red_team", outcome="disabled")
        raise RedTeamDisabled("the red-team entry point is off (parameter ai.red_team_entry_points)")
    from careconnect_lib.bedrock import GovernedModel
    from investigation import redteam
    return redteam.probe(event, GovernedModel.from_env())

@lru_cache(maxsize=1)
def _connector_deps():
    from investigation import connector
    return connector.deps_from_env()
def connector_handler(event, context=None):
    """The AgentCore Gateway (MCP) target: the four read tools, scope rebuilt from the stored task (investigation/connector.py)."""
    from investigation import connector
    return connector.handle(event, context, _connector_deps())
