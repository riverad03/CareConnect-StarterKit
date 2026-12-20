"""The review panel's infrastructure, read from the Terraform text (nothing is applied by these tests).
They hold the lines that matter: everything is behind the investigation flag, the widget is limited to one queue, web chats and one group,
the review API's CORS names the panel and nothing else, the chat-end event carries only a conversation ID, and the chat-end function can't
decide a review or read a document.
"""
from __future__ import annotations
import re
from pathlib import Path
INFRA = Path(__file__).resolve().parents[1] / "infra"
PANEL = (INFRA / "investigation_panel.tf").read_text(encoding="utf-8")
def resources(source: str):
    return re.findall(r'^(resource|data) "([a-z_0-9]+)" "([a-z_0-9]+)" \{\n(.*?)^\}\n', source, re.M | re.S)
def test_every_panel_resource_exists_only_with_the_investigation():
    for kind, rtype, name, body in resources(PANEL):
        if rtype == "aws_s3_object" and name == "panel_dist":
            assert "for_each     = local.panel_dist_files" in body and "local.inv ? fileset" in PANEL        # empty when the investigation is off
            continue
        assert re.search(r"count\s+= local\.inv( && [^\n]+)? \? 1 : 0", body), f"{rtype}.{name} is not behind the flag"
def test_the_widget_is_for_web_chats_in_one_queue_for_one_group():
    widget = PANEL[PANEL.index('resource "genesyscloud_integration" "panel_widget"'):]
    widget = widget[: widget.index("\n}\n")]
    assert 'communicationTypeFilter = "webmessaging"' in widget and "queueIdFilterList       = [local.escalation_queue_id]" in widget
    assert "groups                  = [genesyscloud_group.panel[0].id]" in widget and "enableWorkitemFilter    = false" in widget
    assert "local.escalation_queue_id != null" in widget            # no queue to filter on means no widget, never a widget on every chat
def test_the_group_holds_the_listed_people_and_the_preferred_agent_only():
    assert "var.investigation_panel_member_ids" in PANEL and "var.investigation_reviewer_user_id" in PANEL
    assert PANEL.count("member_ids    = local.panel_member_ids") == 1
def test_sign_in_is_pkce_with_no_secret_and_a_fixed_redirect():
    client = PANEL[PANEL.index('resource "genesyscloud_oauth_client" "panel"'):]
    client = client[: client.index("\n}\n")]
    assert 'authorized_grant_type    = "CODE"' in client and "registered_redirect_uris = [local.panel_url]" in client
    assert "secret" not in client.lower()
def test_the_review_api_allows_only_the_panels_origin():
    api = (INFRA / "investigation.tf").read_text(encoding="utf-8")
    cors = api[api.index("cors_configuration"):]
    cors = cors[: cors.index("\n  }\n")]
    assert 'allow_origins = ["https://${aws_cloudfront_distribution.panel[0].domain_name}"]' in cors and '"*"' not in cors
    assert 'chat   = "GET /reviews/by-conversation/{conversation_id}"' in api
def test_the_panel_files_are_private_encrypted_and_served_only_through_cloudfront():
    assert "block_public_policy     = true" in PANEL and "kms_master_key_id = aws_kms_key.panel[0].arn" in PANEL
    assert "origin_access_control_id = aws_cloudfront_origin_access_control.panel[0].id" in PANEL
    assert '"AWS:SourceArn"' in PANEL and "frame-ancestors https://apps." in PANEL and "X-Frame-Options" not in PANEL.replace("No X-Frame-Options", "")
def test_the_chat_end_event_is_one_topic_trimmed_to_a_conversation_id():
    assert 'eventFilter       = ["v2.detail.events.conversation.{id}.customer.end"]' in PANEL
    assert 'input_paths    = { conversation_id = "$.detail.eventBody.conversationId" }' in PANEL
    assert 'input_template = "{\\"conversation_id\\": <conversation_id>}"' in PANEL
    assert "source_arn    = aws_cloudwatch_event_rule.chat_end[0].arn" in PANEL
def test_the_chat_end_function_opens_workitems_and_nothing_else():
    iam = (INFRA / "investigation_iam.tf").read_text(encoding="utf-8")
    body = iam[iam.index('data "aws_iam_policy_document" "investigation_chatend"'):]
    body = body[: body.index("\n}\n")]
    granted = set(re.findall(r'"([a-z0-9-]+:[A-Za-z*]+)"', body)) - {"kms:ViaService"}
    assert granted == {"dynamodb:GetItem", "dynamodb:Query", "dynamodb:UpdateItem", "secretsmanager:GetSecretValue", "kms:Decrypt", "ssm:GetParameter"}
    assert not {"s3:GetObject", "s3:PutObject", "states:SendTaskSuccess", "bedrock:InvokeModel", "lambda:InvokeFunction"} & granted
def test_the_panel_needs_the_org_id_and_a_built_panel():
    main = (INFRA / "main.tf").read_text(encoding="utf-8")
    assert "var.genesys_org_id != null" in main and "web/dist/index.html" in main
