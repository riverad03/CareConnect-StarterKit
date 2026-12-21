"""Builds the real pipeline, workflow and review API from the environment Terraform sets. Glue only: no decisions here.
Everything that decides something lives in the classes it connects, and those are tested with fakes. This file is what ties
them to DynamoDB, S3, Lambda, AgentCore, Step Functions, SQS and Genesys Cloud, so it is the part not tested against AWS.
"""
from __future__ import annotations
import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from types import SimpleNamespace
from careconnect_lib import config as env
from .settings import Settings
A2A_TIMEOUT_SECONDS = 60
def _now() -> datetime:
    return datetime.now(timezone.utc)
def invoke_investigator(task_id: str) -> dict:
    """POST {task_id} to the investigator's AgentCore Runtime, signed with SigV4 (as the bridge does for the specialist).
    The body is a task ID and nothing else: the runtime reads everything else from the stored task."""
    import boto3
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    session = boto3.session.Session()
    region, arn = session.region_name, env.get("INVESTIGATOR_RUNTIME_ARN")
    url = f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{urllib.parse.quote(arn, safe='')}/invocations?qualifier=DEFAULT"
    payload = json.dumps({"task_id": task_id}).encode()
    session_id = (task_id.replace("_", "x") * 2)[:64]                     # AgentCore needs 33+ characters; one task, one session
    request = AWSRequest(method="POST", url=url, data=payload, headers={
        "Content-Type": "application/json", "Accept": "application/json", "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": session_id})
    SigV4Auth(session.get_credentials().get_frozen_credentials(), "bedrock-agentcore", region).add_auth(request)
    http = urllib.request.Request(url, data=payload, headers=dict(request.headers.items()), method="POST")
    try:
        with urllib.request.urlopen(http, timeout=A2A_TIMEOUT_SECONDS) as response:  # nosec B310 - fixed https URL
            return json.loads(response.read())
    except TimeoutError as exc:
        from .engine import Retryable
        raise Retryable("the investigator timed out") from exc
def build() -> SimpleNamespace:
    """The real objects. Called once per Lambda container, on first use, so importing a handler needs no AWS settings."""
    import boto3
    from careconnect_lib.bedrock import GovernedModel
    from bridge import handler as bridge
    from .conversations import DynamoLinks, GenesysConversations, GenesysParticipation, GenesysWorkitems
    from .coordinator import Coordinator
    from .documents import S3DocumentStore, S3PacketStore
    from .engine import Engine, SqsDeadLetters
    from .facts_source import Module08Facts, lambda_invoke
    from .pipeline import Pipeline
    from .review_api import ReviewApi
    from .reviews import DynamoReviewStore
    from .roles import GenesysRoleLookup
    from .runtime_app import load_scenario_config
    from .store import DynamoTaskStore
    from .verifier import Verifier
    from .waits import DynamoWaitStore
    from .workflow import Workflow
    cfg, version = load_scenario_config()
    scenario, settings = cfg["investigation"], Settings.from_env()
    table, bucket = env.get("INVESTIGATION_TABLE"), env.get("INVESTIGATION_BUCKET")
    tasks, reviews, packets = DynamoTaskStore(table), DynamoReviewStore(table), S3PacketStore(bucket)
    engine = Engine(tasks, SqsDeadLetters(env.get("INVESTIGATION_DLQ_URL")))
    preferred_agent = env.get("INVESTIGATION_REVIEWER_USER_ID", "")       # optional: the workitem's preferred agent only; it never limits who decides
    # resolve(token) uses the reviewer's own token. roles_of(user_id), used by the recheck, needs the service credential: without it
    # every recheck counts the reviewer as holding no role and opens a new review (sandbox, December 2026).
    from careconnect_lib.genesys import GenesysClient
    region = env.get("GENESYS_REGION")
    genesys = GenesysClient(region, env.get("GENESYS_SECRET_ARN"))
    roles = GenesysRoleLookup(region, client=genesys)
    sfn = boto3.client("stepfunctions")
    # Where a review goes (escalation.py). The queue is read at run time from module 01's published queue IDs, by the pack's key.
    from .escalation import Escalation, EscalationSettings
    ssm = boto3.client("ssm")
    escalation = Escalation(
        EscalationSettings(queue_key=env.get("ESCALATION_QUEUE_KEY", ""), queue_ids_parameter=env.get("ESCALATION_QUEUE_IDS_PARAMETER", ""),
                           workbin_id=env.get("ESCALATION_WORKBIN_ID", ""), worktype_id=env.get("ESCALATION_WORKTYPE_ID", ""), preferred_agent_id=preferred_agent),
        genesys, lambda name: ssm.get_parameter(Name=name)["Parameter"]["Value"])
    def specialist(request: dict) -> dict:
        reply = bridge.reply_data(bridge.invoke_agent(bridge.a2a_message(request), bridge.session_id(None)))
        if reply is None or "error" in reply:
            from .pipeline import RuntimeRejected
            raise RuntimeRejected("the specialist refused the request")
        return reply
    pipeline = Pipeline(
        engine=engine, store=tasks, documents=S3DocumentStore(bucket), packets=packets, reviews=reviews, roles=roles,
        coordinator=Coordinator.from_config(cfg), verifier=Verifier(GovernedModel.from_env(), settings.verifier_enabled),
        facts=Module08Facts(lambda_invoke(env.get("EHR_READ_FUNCTION"))), specialist=specialist, invoke_runtime=invoke_investigator,
        clock=_now, policy_version=version, reviewer_role=scenario["review"]["role_name"],
        review_ttl_seconds=int(scenario["review"]["ttl_hours"]) * 3600)
    links = DynamoLinks(table)
    workflow = Workflow(
        pipeline=pipeline, tasks=tasks, reviews=reviews, waits=DynamoWaitStore(table), engine=engine,
        send_success=lambda token, output: sfn.send_task_success(taskToken=token, output=json.dumps(output)),
        clock=_now, wait_ttl_seconds=int(scenario["review"]["ttl_hours"]) * 3600 * 2, escalation=escalation,
        links=links, conversations=GenesysConversations(genesys))
    api = ReviewApi(reviews=reviews, tasks=tasks, packets=packets, roles=roles, reviewer_role=scenario["review"]["role_name"],
                    ai_label=env.get("AI_LABEL"), clock=_now, after_decision=workflow.release_wait,
                    links=links, participation=GenesysParticipation(region), reasons=cfg["reasons"], messages=scenario["messages"],
                    workitems=GenesysWorkitems(region, env.get("ESCALATION_WORKTYPE_ID", "")))
    return SimpleNamespace(pipeline=pipeline, workflow=workflow, api=api)
