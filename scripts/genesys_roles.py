#!/usr/bin/env python3
"""Genesys Cloud role helpers for module 04's review panel. Additive only, and a dry run unless you pass --apply.

    add-reviewer              Give one person what a prior authorization specialist needs: the reviewer role, and optionally
                              membership of the review queue and of the review panel group.
    add-service-permissions   Add the permissions module 04's service OAuth client needs (workitem terminate and the others) to ITS
                              custom role. Default roles (such as Master Admin) can't be edited and already hold them: it says so.

Usage:
    uv run scripts/genesys_roles.py add-reviewer --params params/<d>.yaml --user-id <id> [--add-to-queue] [--add-to-panel-group] [--apply]
    uv run scripts/genesys_roles.py add-service-permissions --params params/<d>.yaml [--role-id <id>] [--apply]

Why it never uses the Terraform resource genesyscloud_user_roles: that resource REPLACES every role a user holds. This script only adds:
    role    PUT  /api/v2/authorization/roles/{roleId}/users/add        (adds these users; the others keep the role. Needs authorization:grant:add)
    queue   POST /api/v2/routing/queues/{queueId}/members?delete=false (adds; needs routing:queue:edit or routing:queueMember:manage)
    group   POST /api/v2/groups/{groupId}/members                      (adds, with the group's current version)
    service PUT  /api/v2/authorization/roles/{roleId}                  (the role's own permissions plus the missing ones; needs authorization:role:edit)

The credential is the deployment's Genesys OAuth client (GENESYSCLOUD_* in the shell, or module 12's secret), so it needs those permissions.
Prints Genesys Cloud IDs and outcomes only, never names, tokens or secrets. Staff IDs only; synthetic data; demo only.
Exit codes: 0 = done (or nothing to do), 1 = a call failed or the change isn't possible, 2 = usage or setup.
"""
from __future__ import annotations
import argparse
import json
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import EXIT_FINDINGS, EXIT_OK, REPO_ROOT, fail_usage, load_json, load_yaml  # noqa: E402
import params as params_tool  # noqa: E402
import preflight  # noqa: E402

MODULE_04, MODULE_01 = "04-multi-agent", "01-front-door"
Transport = Callable[[str, str, dict, Optional[bytes]], tuple[int, Any]]


class Api:
    """A Genesys Cloud client that only changes things when `apply` is true; reads always run."""
    def __init__(self, region: str, client_id: str, client_secret: str, transport: Transport, apply: bool, out: Callable[[str], None] = print):
        self.genesys = preflight.Genesys(region, client_id, client_secret, transport)
        self.transport, self.apply, self.out = transport, apply, out
        self.domain = self.genesys.domain

    def login(self) -> bool:
        try:
            return self.genesys.login() == 200 and self.genesys._token is not None
        except Exception:  # noqa: BLE001 - kind only
            return False

    def get(self, path: str) -> tuple[int, Any]:
        return self.genesys.get(path)

    def send(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {self.genesys._token}", "Content-Type": "application/json"}
        return self.transport(method, f"https://api.{self.domain}{path}", headers, json.dumps(body).encode("utf-8"))


# --------------------------------------------------------------------------- what to change, from the parameters and SSM
def pack_values(params: dict) -> tuple[Optional[str], Optional[str]]:
    """(reviewer role name, the review queue's module 01 key) from the scenario pack."""
    path = REPO_ROOT / "journey" / params["scenario"]["pack"] / "steps" / "3-multi-agent.yaml"
    investigation = (load_yaml(path) or {}).get("investigation") or {}
    return (investigation.get("review") or {}).get("role_name"), (investigation.get("escalation") or {}).get("queue")


def find_role_id(api: Api, params: dict, outputs: dict[str, str]) -> Optional[str]:
    published = outputs.get("reviewer_role_id")
    if published and published != "-":
        return published
    name, _ = pack_values(params)           # the role isn't managed by Terraform (or not applied yet): find it by its exact name
    if not name:
        return None
    status, found = api.get(f"/api/v2/authorization/roles?pageSize=100&name={urllib.parse.quote(name)}")
    match = next((r for r in (found or {}).get("entities") or [] if r.get("name") == name), None) if status == 200 else None
    return match["id"] if match else None


def find_queue_id(session, params: dict, deployment: str) -> Optional[str]:
    _, key = pack_values(params)
    if not key:
        return None
    try:
        raw = session.client("ssm").get_parameter(Name=f"/careconnect/{deployment}/{MODULE_01}/queue_ids")["Parameter"]["Value"]
        value = json.loads(raw).get(key)
    except Exception:  # noqa: BLE001 - module 01 isn't deployed, or the key isn't there
        return None
    return value if isinstance(value, str) and value else None


def member_ids(api: Api, path: str) -> Optional[set[str]]:
    """Every member ID of a queue or group (paged); None when it couldn't be read."""
    found: set[str] = set()
    page = 1
    while True:
        status, body = api.get(f"{path}{'&' if '?' in path else '?'}pageSize=100&pageNumber={page}")
        if status != 200 or body is None:
            return None
        found |= {e["id"] for e in body.get("entities") or [] if e.get("id")}
        if page >= int(body.get("pageCount") or 1):
            return found
        page += 1


# --------------------------------------------------------------------------- add-reviewer
def step(api: Api, label: str, ident: str, already: Optional[bool], change: Callable[[], tuple[int, Any]]) -> bool:
    """One additive change. Prints the outcome (IDs only). True when nothing failed."""
    if already is None:
        api.out(f"{label} {ident}: could not be read, not changed")
        return False
    if already:
        api.out(f"{label} {ident}: already a member")
        return True
    if not api.apply:
        api.out(f"{label} {ident}: would add (dry run; --apply to change)")
        return True
    status, _ = change()
    ok = status in (200, 201, 202, 204)
    api.out(f"{label} {ident}: {'added' if ok else f'FAILED (HTTP {status})'}")
    return ok


def add_reviewer(api: Api, params: dict, outputs: dict[str, str], user_id: str, queue_id: Optional[str], want_queue: bool,
                 want_group: bool) -> int:
    status, user = api.get(f"/api/v2/users/{user_id}?expand=authorization")
    if status != 200 or not user:
        api.out(f"user {user_id}: not found or not readable (HTTP {status})")
        return EXIT_FINDINGS
    role_id = find_role_id(api, params, outputs)
    if not role_id:
        api.out("reviewer role: not found. Apply module 04 first (investigation.manage_reviewer_role), or create the role named in the pack")
        return EXIT_FINDINGS
    held = {r.get("id") for r in (user.get("authorization") or {}).get("roles") or []}
    ok = step(api, "role", role_id, role_id in held, lambda: api.send("PUT", f"/api/v2/authorization/roles/{role_id}/users/add", [user_id]))
    if want_queue:
        if not queue_id:
            api.out("queue: not found (module 01 isn't deployed, or the pack's queue key isn't in its queue_ids)")
            ok = False
        else:
            members = member_ids(api, f"/api/v2/routing/queues/{queue_id}/members")
            ok &= step(api, "queue", queue_id, None if members is None else user_id in members,
                       lambda: api.send("POST", f"/api/v2/routing/queues/{queue_id}/members?delete=false", [{"id": user_id}]))
    if want_group:
        group_id = outputs.get("review_panel_group_id")
        if not group_id or group_id == "-":
            api.out("panel group: not found (module 04's investigation panel isn't deployed)")
            ok = False
        else:
            members = member_ids(api, f"/api/v2/groups/{group_id}/members")
            gstatus, group = api.get(f"/api/v2/groups/{group_id}")

            def add_to_group() -> tuple[int, Any]:
                return api.send("POST", f"/api/v2/groups/{group_id}/members", {"memberIds": [user_id], "version": (group or {}).get("version")})
            ok &= step(api, "group", group_id, None if members is None or gstatus != 200 else user_id in members, add_to_group)
    return EXIT_OK if ok else EXIT_FINDINGS


# --------------------------------------------------------------------------- add-service-permissions
def merge_permissions(policies: list[dict], needed: list[str]) -> tuple[list[dict], list[str]]:
    """The role's own policies plus the missing permissions. Nothing is removed or narrowed. Returns (policies, the permissions added)."""
    merged = [dict(p) for p in policies]
    added = []
    for permission in needed:
        if preflight.granted(merged, permission):
            continue
        domain, entity, action = permission.split(":")
        same = next((p for p in merged if p.get("domain") == domain and p.get("entityName") == entity and not p.get("resourceConditionNode")), None)
        if same is not None:
            same["actionSet"] = sorted(set(same.get("actionSet") or []) | {action})
        else:
            merged.append({"domain": domain, "entityName": entity, "actionSet": [action]})
        added.append(permission)
    return merged, added


def add_service_permissions(api: Api, client_id: str, role_id: Optional[str]) -> int:
    status, client = api.get(f"/api/v2/oauth/clients/{client_id}")
    if status != 200 or not client:
        api.out(f"service client {client_id}: not readable (HTTP {status}); needs oauth:client:view")
        return EXIT_FINDINGS
    role_ids = sorted({r["roleId"] for r in client.get("roleDivisions") or []} | set(client.get("roleIds") or []))
    roles = []
    for rid in role_ids:
        status, role = api.get(f"/api/v2/authorization/roles/{rid}")
        if status != 200 or not role:
            api.out(f"role {rid}: not readable (HTTP {status}); needs authorization:role:view")
            return EXIT_FINDINGS
        roles.append(role)
    needed = preflight.INVESTIGATION_SERVICE_PERMISSIONS
    every = [p for role in roles for p in role.get("permissionPolicies") or []]
    missing = [p for p in needed if not preflight.granted(every, p)]
    if not missing:
        api.out(f"service client {client_id}: its {len(roles)} role(s) already grant all {len(needed)} permissions. Nothing to do")
        return EXIT_OK
    editable = [r for r in roles if not r.get("default") and (role_id is None or r["id"] == role_id)]
    for r in roles:
        if r.get("default"):
            api.out(f"role {r['id']}: a default role, which can't be edited")
    if len(editable) != 1:
        api.out(f"missing {', '.join(missing)}. " + ("No custom role to add them to: give the client a custom role in Admin > Integrations > OAuth."
                if not editable else "More than one custom role: pass --role-id with the one to change."))
        return EXIT_FINDINGS
    role = editable[0]
    merged, added = merge_permissions(role.get("permissionPolicies") or [], needed)
    label = f"role {role['id']}"
    if not api.apply:
        api.out(f"{label}: would add {', '.join(added)} (dry run; --apply to change). Its other {len(role.get('permissionPolicies') or [])} policies stay as they are")
        return EXIT_OK
    body = {"name": role["name"], "description": role.get("description", ""), "permissions": role.get("permissions") or [], "permissionPolicies": merged}
    status, _ = api.send("PUT", f"/api/v2/authorization/roles/{role['id']}", body)
    ok = status in (200, 201)
    api.out(f"{label}: {'added ' + ', '.join(added) if ok else f'FAILED (HTTP {status})'}")
    return EXIT_OK if ok else EXIT_FINDINGS


# --------------------------------------------------------------------------- CLI
def run(args, session=None, transport: Transport = preflight._urllib, env: Optional[dict[str, str]] = None,
        out: Callable[[str], None] = print) -> int:
    env = dict(os.environ) if env is None else env
    if not args.params.exists():
        return fail_usage(f"{args.params} not found")
    raw = load_yaml(args.params)
    findings = params_tool.validate(raw)
    if findings:
        return fail_usage("the parameters file is not valid: " + "; ".join(findings))
    params = params_tool.apply_defaults(load_json(params_tool.SCHEMA_PATH), raw)
    deployment, region = params["deployment"]["name"], params["genesys"]["region"]
    if session is None:
        import boto3
        session = boto3.session.Session(region_name=params["aws"]["region"])
    if env.get("GENESYSCLOUD_REGION") and env["GENESYSCLOUD_REGION"] != region:
        return fail_usage(f"GENESYSCLOUD_REGION isn't genesys.region ({region})")
    creds, source = preflight.genesys_credentials(params, env, session)
    if creds is None:
        return fail_usage(source)
    api = Api(region, creds[0], creds[1], transport, args.apply, out)
    if not api.login():
        return fail_usage("the Genesys Cloud login refused the client")
    out(f"{'APPLY' if args.apply else 'dry run'}: deployment {deployment}, Genesys Cloud {region}")
    if args.command == "add-service-permissions":
        return add_service_permissions(api, creds[0], args.role_id)
    outputs = preflight.module_outputs(session, deployment, MODULE_04)
    return add_reviewer(api, params, outputs, args.user_id, find_queue_id(session, params, deployment), args.add_to_queue, args.add_to_panel_group)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("add-reviewer", "add-service-permissions"):
        p = sub.add_parser(name)
        p.add_argument("--params", type=Path, required=True)
        p.add_argument("--apply", action="store_true", help="make the change (default: a dry run that only reads)")
        if name == "add-reviewer":
            p.add_argument("--user-id", required=True, help="the Genesys Cloud user ID of the specialist (a staff ID)")
            p.add_argument("--add-to-queue", action="store_true", help="also add them to the review queue (module 01's queue for the pack's key)")
            p.add_argument("--add-to-panel-group", action="store_true", help="also add them to the review panel group (module 04)")
        else:
            p.add_argument("--role-id", help="the custom role to change, when the service client has more than one")
    args = parser.parse_args(argv)
    if args.command == "add-reviewer":
        import re
        if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", args.user_id):
            return fail_usage("--user-id must be a Genesys Cloud user ID (a lowercase UUID)")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
