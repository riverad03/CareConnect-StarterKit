"""The wiring (spec task 5.1): the handlers Step Functions and API Gateway call, built from the environment Terraform sets,
over real DynamoDB and S3 code paths on moto. The investigator model, the specialist's model, the role lookup, module 08's
facts and Step Functions' SendTaskSuccess are stand-ins; everything between them is the real classes, so a wiring mistake (a wrong
argument, a missing setting, a store that isn't shared) shows up here instead of on the first deployment.
This does not show the deployment works: IAM, networking, AgentCore and Genesys Cloud are not in it.
"""
from __future__ import annotations
import json
import boto3
import pytest
from moto import mock_aws
from conftest import CONFIG
from fakes import FakeAuditLog, FakeBedrock, FakeRoleLookup, governed
from agent import core
from careconnect_lib.bedrock import GovernedModel
from investigation import runtime_app, wiring
from investigation.documents import S3DocumentStore
from investigation.index import DynamoPassageIndex
from investigation.ingest import ingest
from investigation.intake import intake
import review_handler
import workflow_handlers
from stack import ROLE, NURSE, NURSE_TOKEN, TOKENS, ALLOWED, A, StaticFacts, script_confirmed, specialist_runtime
from test_tools import TEXTS
NOW_ENV = {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing", "AWS_DEFAULT_REGION": "us-east-1"}  # pragma: allowlist secret
FUNCTION = "ehr-read-fn"
INVESTIGATION = {
    "criteria": [{"id": "fact_one", "procedure_id": "scan", "plan_id": "plan_b", "freshness_days": 3650, "definition": "A made-up definition.",
                  "source_types": list(ALLOWED)}],
    "review": {"role_name": ROLE, "ttl_hours": 72},
    "messages": {"pending_review": "Pending.", "needs_info": "More.", "unresolved": "Unresolved."},
}
@pytest.fixture
def aws(monkeypatch):
    for k, v in NOW_ENV.items():
        monkeypatch.setenv(k, v)
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="inv", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}, {"AttributeName": "sk", "AttributeType": "S"}])
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket="inv-bucket")
        s3.put_bucket_versioning(Bucket="inv-bucket", VersioningConfiguration={"Status": "Enabled"})
        version = s3.put_object(Bucket="inv-bucket", Key="agent-config.json", Body=json.dumps({**CONFIG, "investigation": INVESTIGATION}).encode())["VersionId"]
        for k, v in {"INVESTIGATION_TABLE": "inv", "INVESTIGATION_BUCKET": "inv-bucket", "INVESTIGATION_DLQ_URL": "https://sqs.example/dlq",
                     "CARECONNECT_AGENT_CONFIG_BUCKET": "inv-bucket", "CARECONNECT_AGENT_CONFIG_KEY": "agent-config.json",
                     "CARECONNECT_AGENT_CONFIG_VERSION": version, "EHR_READ_FUNCTION": FUNCTION, "GENESYS_REGION": "us-east-1",
                     "INVESTIGATION_REVIEWER_USER_ID": NURSE, "AI_LABEL": "AI-generated:", "GENESYS_SECRET_ARN": "arn:aws:secretsmanager:us-east-1:111122223333:secret:genesys", "INVESTIGATION_ENABLED": "true",  # careconnect:allow-hardcoded: a made-up secret ARN (documentation account ID) for a test
                     "INVESTIGATION_VERIFIER_ENABLED": "true", "INVESTIGATOR_RUNTIME_ARN": "arn:aws:bedrock-agentcore:us-east-1:111122223333:runtime/x"}.items():  # careconnect:allow-hardcoded: a made-up ARN for a test
            monkeypatch.setenv(k, v)
        yield version
@pytest.fixture
def built(aws, monkeypatch):
    """The real build(), with the four stand-ins patched in."""
    from bridge import handler as bridge
    import investigation.roles as roles_module
    model_holder = {}
    monkeypatch.setattr(GovernedModel, "from_env", classmethod(lambda cls, **kw: model_holder["model"]))
    model_holder["model"] = governed(FakeBedrock([], policy=lambda r: __import__("fakes").text_reply(json.dumps(
        {"candidate_status": "supported", "findings": [{"evidence": "e1", "status": "supported", "flags": []}]}))), FakeAuditLog())
    seen_lookup = {}
    def lookup(region, client=None):
        seen_lookup.update(region=region, client=client)
        return FakeRoleLookup(TOKENS)
    monkeypatch.setattr(roles_module, "GenesysRoleLookup", lookup)
    rt = specialist_runtime()
    calls = {"specialist": 0}
    def invoke_agent(body, session):
        calls["specialist"] += 1
        return core.handle(body, rt_factory=lambda: rt)
    monkeypatch.setattr(bridge, "a2a_message", lambda data: data)
    monkeypatch.setattr(bridge, "invoke_agent", invoke_agent)
    monkeypatch.setattr(bridge, "reply_data", lambda rpc: rpc)
    objects = wiring.build()
    deps = runtime_app.deps_from_env()
    deps.model = model_holder["model"]
    monkeypatch.setattr(wiring, "invoke_investigator", lambda task_id: runtime_app.investigate({"task_id": task_id}, deps))
    objects.pipeline.invoke_runtime = lambda task_id: runtime_app.investigate({"task_id": task_id}, deps)
    objects.pipeline.facts = StaticFacts()                  # module 08's read function is a stand-in: the facts source is tested in test_workflow.py
    wakes = []
    objects.workflow.send_success = lambda token, output: wakes.append((token, output))
    for module, attr in ((workflow_handlers, "_built"), (review_handler, "_api")):
        getattr(module, attr).cache_clear()
    monkeypatch.setattr(workflow_handlers, "_built", lambda: objects)
    monkeypatch.setattr(review_handler, "_api", lambda: objects.api)
    objects.deps, objects.model_holder, objects.wakes, objects.calls, objects.seen_lookup = deps, model_holder, wakes, calls, seen_lookup
    # the synthetic documents, written through the real S3 store and DynamoDB index
    docs, index = S3DocumentStore("inv-bucket"), DynamoPassageIndex("inv")
    for doc_id, version, source_type, date, text in (("referral_one", 1, "referral", "2025-08-01", TEXTS["referral"]),
                                                    ("spec_note", 1, "specialist_note", "2025-09-01", TEXTS["spec_v1"])):
        canonical, manifest = ingest(doc_id, version, A, source_type, date, text, references=["spec_note"] if doc_id == "referral_one" else [])
        docs.put(canonical, manifest)
        index.add(manifest, canonical)
    return objects
def admit(built):
    from datetime import datetime, timezone
    from stack import ehr_fact
    result = intake(built.pipeline.coordinator, built.pipeline.engine, tenant="demo", subject_key=A, procedure_id="scan", plan_id="plan_b",
                    statuses=[{"criterion_id": "fact_one", "status": "unknown", "source": "none", "as_of": None}],
                    policy_version=built.pipeline.policy_version, now=datetime.now(timezone.utc), ttl_seconds=7 * 86400)
    task_id = result.task.task_id
    built.model_holder["model"] = governed(FakeBedrock(script_confirmed(task_id)), FakeAuditLog())
    built.deps.model = built.model_holder["model"]
    built.pipeline.verifier.model = governed(FakeBedrock([], policy=lambda r: __import__("fakes").text_reply(json.dumps(
        {"candidate_status": "supported", "findings": [{"evidence": "e1", "status": "supported", "flags": []}]}))), FakeAuditLog())
    return task_id
def test_the_environment_builds_a_working_stack(built):
    assert built.pipeline.reviewer_role == ROLE and built.pipeline.review_ttl == 72 * 3600 and built.pipeline.policy_version
    assert built.workflow.escalation.settings.preferred_agent_id == NURSE            # only the workitem's preferred agent, never who may decide
def test_a_whole_story_through_the_handlers_over_dynamodb_and_s3(built):
    task_id = admit(built)
    assert workflow_handlers.advance_handler({"task_id": task_id}) == {"task_id": task_id, "state": "REVIEW_PENDING"}
    workflow_handlers.register_wait_handler({"task_id": task_id, "token": "pause-token"})  # careconnect:allow-hardcoded: made-up  # pragma: allowlist secret
    assert built.wakes == []
    review = built.api.view(NURSE_TOKEN, task_id)
    response = review_handler.handler({"requestContext": {"http": {"method": "POST"}}, "rawPath": f"/reviews/{task_id}/decision",
                                       "headers": {"authorization": f"Bearer {NURSE_TOKEN}"},
                                       "body": json.dumps({"action": "accept_value", "value": "true", "rationale": "The note confirms it.",
                                                           "expected_version": review["review_version"]})})
    assert response["statusCode"] == 200
    assert built.wakes == [("pause-token", {"task_id": task_id})]
    assert workflow_handlers.resume_handler({"task_id": task_id}) == {"task_id": task_id, "state": "DECIDED"}
    result = built.pipeline.result_for(task_id)
    assert result["determination"] == "not_required" and result["accepted_by"] == NURSE and built.calls["specialist"] == 1
def test_expiry_through_the_handler_over_dynamodb(built):
    task_id = admit(built)
    workflow_handlers.advance_handler({"task_id": task_id})
    workflow_handlers.register_wait_handler({"task_id": task_id, "token": "pause-token"})  # careconnect:allow-hardcoded: made-up  # pragma: allowlist secret
    assert workflow_handlers.expire_handler({"task_id": task_id}) == {"task_id": task_id, "state": "EXPIRED"}
    assert built.pipeline.result_for(task_id) is None and built.calls["specialist"] == 0
def test_a_missing_setting_stops_the_build_with_a_clear_error(aws, monkeypatch):
    monkeypatch.delenv("INVESTIGATION_TABLE")
    with pytest.raises(Exception) as error:
        wiring.build()
    assert "INVESTIGATION_TABLE" in str(error.value)
def test_the_rules_version_is_pinned(aws, monkeypatch):
    monkeypatch.delenv("CARECONNECT_AGENT_CONFIG_VERSION")
    with pytest.raises(RuntimeError, match="pinned"):
        wiring.build()
def test_the_handlers_import_without_any_aws_setting():
    import importlib
    for name in ("workflow_handlers", "review_handler"):
        importlib.reload(importlib.import_module(name))

def test_the_role_lookup_gets_the_service_credential_so_the_recheck_can_ask_genesys(built):
    """Found on the first sandbox review: without a client, roles_of answers 'no roles' and every acceptance is invalidated."""
    from careconnect_lib.genesys import GenesysClient
    client = built.seen_lookup["client"]
    assert isinstance(client, GenesysClient) and client.secret_arn.endswith(":secret:genesys") and built.seen_lookup["region"] == "us-east-1"
def test_the_escalation_reads_its_settings_from_the_environment(aws, monkeypatch):
    for k, v in {"ESCALATION_QUEUE_KEY": "specialists", "ESCALATION_QUEUE_IDS_PARAMETER": "/careconnect/demo/01-front-door/queue_ids",
                 "ESCALATION_WORKBIN_ID": "1b1b1b1b-0000-4000-8000-000000000001", "ESCALATION_WORKTYPE_ID": "2c2c2c2c-0000-4000-8000-000000000002"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(GovernedModel, "from_env", classmethod(lambda cls, **kw: None))
    escalation = wiring.build().workflow.escalation
    assert escalation.settings.queue_key == "specialists" and escalation.settings.usable
    assert escalation.settings.queue_ids_parameter.endswith("/queue_ids") and escalation.genesys.secret_arn.endswith(":secret:genesys")
