"""scripts/genesys_roles.py with a stubbed Genesys Cloud: additive only, a dry run by default, IDs and outcomes only. No network."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import yaml
import genesys_roles as gr
import preflight
from _common import REPO_ROOT

USER, ROLE, QUEUE, GROUP, CLIENT = ("aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000002", "cccccccc-0000-4000-8000-000000000003",
                                    "dddddddd-0000-4000-8000-000000000004", "client-for-tests")
OTHER = "eeeeeeee-0000-4000-8000-000000000005"
HIDDEN = "hidden-value-for-tests"
ENV = {"AWS_REGION": "us-west-2", "GENESYSCLOUD_OAUTHCLIENT_ID": CLIENT, "GENESYSCLOUD_OAUTHCLIENT_SECRET": HIDDEN, "GENESYSCLOUD_REGION": "us-west-2"}


class Org:
    """Answers like Genesys Cloud and records every call that is not a GET."""
    def __init__(self, user_roles=(), queue_members=(), group_members=(), service_roles=None):
        self.user_roles, self.queue_members, self.group_members = list(user_roles), list(queue_members), list(group_members)
        self.service_roles = service_roles if service_roles is not None else []
        self.changes: list[tuple[str, str, object]] = []
        self.methods: list[str] = []

    def __call__(self, method, url, headers, data):
        self.methods.append(method)
        if url.endswith("/oauth/token"):
            return 200, {"access_token": "bearer-for-tests"}  # pragma: allowlist secret  (a fake token in a mocked reply)
        path = url.split(".cloud", 1)[1]
        if method != "GET":
            self.changes.append((method, path, json.loads(data) if data else None))
            return 200, {}
        if path.startswith(f"/api/v2/users/{USER}"):
            return 200, {"id": USER, "authorization": {"roles": [{"id": r} for r in self.user_roles]}}
        if path.startswith(f"/api/v2/routing/queues/{QUEUE}/members"):
            return 200, {"entities": [{"id": m} for m in self.queue_members], "pageCount": 1}
        if path.startswith(f"/api/v2/groups/{GROUP}/members"):
            return 200, {"entities": [{"id": m} for m in self.group_members], "pageCount": 1}
        if path.startswith(f"/api/v2/groups/{GROUP}"):
            return 200, {"id": GROUP, "version": 7}
        if path.startswith("/api/v2/oauth/clients/"):
            return 200, {"roleDivisions": [{"roleId": r["id"], "divisionId": "d"} for r in self.service_roles]}
        for role in self.service_roles:
            if path == f"/api/v2/authorization/roles/{role['id']}":
                return 200, role
        return 404, None


class Session:
    def client(self, name):
        class Ssm:
            def get_parameters_by_path(self, **kw):
                base = kw["Path"]
                return {"Parameters": [{"Name": f"{base}/reviewer_role_id", "Value": ROLE}, {"Name": f"{base}/review_panel_group_id", "Value": GROUP}]}

            def get_parameter(self, Name):  # noqa: N803
                return {"Parameter": {"Value": json.dumps({"prior_auth_specialist": QUEUE})}}
        return Ssm()


def params_file(tmp_path: Path) -> Path:
    data = yaml.safe_load((REPO_ROOT / "params" / "example.yaml").read_text(encoding="utf-8"))
    data["aws"]["region"] = data["genesys"]["region"] = "us-west-2"
    path = tmp_path / "p.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def go(tmp_path, org, command="add-reviewer", **kw):
    lines = []
    args = argparse.Namespace(params=params_file(tmp_path), command=command, apply=kw.get("apply", False), user_id=USER,
                              add_to_queue=kw.get("queue", False), add_to_panel_group=kw.get("group", False), role_id=kw.get("role_id"))
    code = gr.run(args, session=Session(), transport=org, env=ENV, out=lines.append)
    return code, lines


def test_a_dry_run_reads_and_changes_nothing(tmp_path):
    org = Org()
    code, lines = go(tmp_path, org, queue=True, group=True)
    assert code == 0 and org.changes == [] and set(org.methods[1:]) == {"GET"}
    assert sum("would add" in line for line in lines) == 3


def test_apply_adds_the_role_the_queue_and_the_group_member_and_nothing_else(tmp_path):
    org = Org(queue_members=[OTHER], group_members=[OTHER])
    code, lines = go(tmp_path, org, apply=True, queue=True, group=True)
    assert code == 0
    assert org.changes == [("PUT", f"/api/v2/authorization/roles/{ROLE}/users/add", [USER]),
                           ("POST", f"/api/v2/routing/queues/{QUEUE}/members?delete=false", [{"id": USER}]),
                           ("POST", f"/api/v2/groups/{GROUP}/members", {"memberIds": [USER], "version": 7})]


def test_nothing_is_changed_when_the_person_already_has_it_all(tmp_path):
    org = Org(user_roles=[ROLE], queue_members=[USER], group_members=[USER])
    code, lines = go(tmp_path, org, apply=True, queue=True, group=True)
    assert code == 0 and org.changes == [] and all("already" in line for line in lines[1:])


def test_queue_and_group_are_touched_only_when_asked(tmp_path):
    org = Org()
    go(tmp_path, org, apply=True)
    assert [c[1] for c in org.changes] == [f"/api/v2/authorization/roles/{ROLE}/users/add"]


def test_output_has_ids_and_outcomes_only(tmp_path):
    _, lines = go(tmp_path, Org(), apply=True, queue=True, group=True)
    text = "\n".join(lines)
    assert HIDDEN not in text and "bearer-for-tests" not in text and CLIENT not in text


def test_merge_adds_permissions_and_removes_nothing():
    existing = [{"domain": "workitems", "entityName": "workitem", "actionSet": ["add", "view"]}, {"domain": "routing", "entityName": "queue", "actionSet": ["*"]}]
    merged, added = gr.merge_permissions(existing, ["workitems:workitem:terminate", "workitems:workitem:view", "conversation:communication:view"])
    assert added == ["workitems:workitem:terminate", "conversation:communication:view"]
    assert merged[0]["actionSet"] == ["add", "terminate", "view"] and merged[1] == existing[1] and len(merged) == 3
    assert existing[0]["actionSet"] == ["add", "view"]            # the input is not changed


def role(default=False, perms=()):
    return {"id": ROLE, "name": "Service", "description": "d", "default": default, "permissions": ["x"],
            "permissionPolicies": [{"domain": p.split(":")[0], "entityName": p.split(":")[1], "actionSet": [p.split(":")[2]]} for p in perms]}


def test_a_default_role_is_never_edited_and_a_role_that_has_everything_needs_nothing(tmp_path):
    org = Org(service_roles=[role(default=True, perms=preflight.INVESTIGATION_SERVICE_PERMISSIONS[:-1])])
    code, lines = go(tmp_path, org, "add-service-permissions", apply=True)
    assert code == 1 and org.changes == [] and any("default role" in line for line in lines)
    org = Org(service_roles=[role(perms=preflight.INVESTIGATION_SERVICE_PERMISSIONS)])
    code, lines = go(tmp_path, org, "add-service-permissions", apply=True)
    assert code == 0 and org.changes == [] and any("Nothing to do" in line for line in lines)


def test_a_custom_service_role_gets_only_the_missing_permissions_added(tmp_path):
    have = ["architect:flow:add", "workitems:workitem:add"]
    org = Org(service_roles=[role(perms=have)])
    code, lines = go(tmp_path, org, "add-service-permissions")
    assert code == 0 and org.changes == [] and any("would add" in line for line in lines)
    code, lines = go(tmp_path, org, "add-service-permissions", apply=True)
    ((method, path, body),) = org.changes
    assert code == 0 and method == "PUT" and path == f"/api/v2/authorization/roles/{ROLE}"
    for permission in have + preflight.INVESTIGATION_SERVICE_PERMISSIONS:
        assert preflight.granted(body["permissionPolicies"], permission)
    assert body["permissions"] == ["x"] and body["name"] == "Service"
