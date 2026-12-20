#!/usr/bin/env python3
"""Before the first deploy: check what the chosen modules need, without changing anything.
Usage:
    uv run scripts/preflight.py --params params/<d>.yaml                    # every module
    uv run scripts/preflight.py --params params/<d>.yaml --modules 12,08,07
    uv run scripts/preflight.py --params params/<d>.yaml --try 07-agent-assist   # the module's try set
Checks, one line each (pass, fail or unknown, with what to do):
    Parameters      params.py validate
    Tools           uv; Terraform >= 1.9; AWS CLI v2; Node 22 when module 09 is chosen
    AWS account     STS caller matches aws.account_id (when set); the AWS CLI's default Region is aws.region
    Bedrock         aws bedrock get-foundation-model-availability for ai.model_id (modules that call
                    Bedrock: 04, 05, 07, 12) and the embedding model (07)
    Guardrail drift when module 12 is deployed and a chosen module calls Bedrock: each case in the
                    pack's guardrail_probe (journey/<pack>/evals/e10-redteam.yaml) goes to the deployed
                    PHI guardrail version alone (ApplyGuardrail, source INPUT); fails when a case isn't
                    blocked or masked as listed
    Genesys token   GENESYSCLOUD_* from the shell, else module 12's secret when 12 is deployed
    Org features    one GET per feature the chosen modules list (BUSINESS_INTENT.md Section 8.3)
    OAuth roles     the client's roles against REQUIRED_PERMISSIONS for the chosen modules
Read-only: AWS reads (STS, SSM, Secrets Manager GetSecretValue for module 12's
secret, the Bedrock availability read), Bedrock ApplyGuardrail calls (they
evaluate text and change nothing) and Genesys Cloud GETs. The OAuth token
request is the only POST. Every Genesys endpoint here was confirmed with a GET
on the sandbox org. It never prints a secret, a token or the client ID, and
for the guardrail probe only case IDs and the guardrail's actions, never text.
Exit codes: 0 = no check failed (unknowns allowed), 1 = a check failed, 2 = usage.
"""
from __future__ import annotations
import argparse
import base64
import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import EXIT_FINDINGS, EXIT_OK, MODULES_DIR, REPO_ROOT, fail_usage, load_json, load_yaml  # noqa: E402
import params as params_tool  # noqa: E402
sys.path.insert(0, str(REPO_ROOT / "shared" / "python"))
from careconnect_lib.genesys import DOMAINS  # noqa: E402
# Module 07's embedding model (modules/07-agent-assist/infra/variables.tf, embedding_model_id default).
EMBEDDING_MODEL = "amazon.titan-embed-text-v2:0"
# Cross-Region inference profile prefixes: the base model is what the account needs access to.
PROFILE_PREFIXES = ("us", "eu", "apac", "global", "jp", "au", "ca", "us-gov")
# Feature in a manifest's genesys_features -> (name as in BUSINESS_INTENT.md Section 8.3, GET path).
# Each path was confirmed with a GET on the sandbox org. Features not listed have no read probe.
FEATURE_PROBES = {
    "data_actions": ("Integrations and data actions (Web Services Data Actions)",
                     "/api/v2/integrations/types/custom-rest-actions"),
    "architect_digital_bot_flows": ("Architect digital bot flows", "/api/v2/flows?type=digitalbot&pageSize=1"),
    "architect_workflows": ("Architect inbound flows and workflows", "/api/v2/flows?type=workflow&pageSize=1"),
    "web_messaging": ("Web messaging deployment", "/api/v2/webdeployments/deployments"),
    "eventbridge_integration": ("Amazon EventBridge integration",
                                "/api/v2/integrations/types/amazon-eventbridge-source"),
    "task_management": ("Task Management (workitems)", "/api/v2/taskmanagement/workitems/schemas"),
    "voice_transcription": ("Voice transcription with low-latency transcription",
                            "/api/v2/routing/settings/transcription"),
    "client_app_interaction_widget": ("Client App integration (agent workspace)",
                                      "/api/v2/integrations/types/embedded-client-app-interaction-widget"),
    "agentic_virtual_agent": ("Agentic Virtual Agent (AVA)", "/api/v2/agentic/virtualagents?pageSize=1"),
    "open_messaging": ("Open messaging", "/api/v2/conversations/messaging/integrations/open"),
}
# Permissions the OAuth client needs per module (RUNBOOK Section 3 and each README's Prerequisites).
# Every name is in the sandbox org's permission catalog. The modules' own deploys need more
# (view and edit of what they create); these are the ones that most often are missing.
REQUIRED_PERMISSIONS = {
    "01": ["architect:flow:add", "architect:flow:publish", "routing:queue:add", "routing:wrapupCode:add",
           "webDeployments:deployment:add", "webDeployments:configuration:add"],
    "02": ["integrations:integration:add", "workitems:workbin:add", "workitems:worktype:add",
           "workitems:workitem:add", "conversation:callback:create", "conversation:communication:disconnect"],
    "03": ["integrations:integration:add", "integrations:action:add", "agentic:virtualAgent:add",
           "agentic:virtualAgentVersion:add", "architect:flow:add", "architect:flow:publish",
           "conversation:participant:attributesedit", "analytics:conversationDetail:view"],
    "04": ["integrations:integration:add", "integrations:action:add", "workitems:workbin:add", "workitems:worktype:add",
           "workitems:workitem:add", "oauth:client:add", "directory:group:add"],     # the last two: the review panel (investigation on)
    "05": ["architect:flow:add", "architect:flow:publish", "processautomation:trigger:add",
           "integrations:integration:add", "integrations:action:add", "conversation:participant:attributesedit",
           "conversation:message:view", "routing:queue:add"],
    "06": ["integrations:integration:add", "routing:transcriptionSettings:view"],
    "07": [],
    "08": ["integrations:integration:add", "integrations:action:add", "integrations:action:execute"],
    "09": ["oauth:client:add", "directory:group:add", "integrations:integration:add", "routing:queue:add",
           "conversation:callback:create"],
    "10": ["messaging:integration:add", "conversation:message:create"],
    "11": ["analytics:conversationDetail:view"],
    "12": [],
}
# Module 04's evidence investigation (investigation.enabled), on top of the list above. The service OAuth client (module 12's secret) makes
# these calls from AWS: it creates, finds, closes and terminates review workitems, reads the worktype's statuses and reads a chat, and the
# deterministic handoff writes participant data and moves a chat to the review queue (POST .../participants/{id}/replace/queue).
# Each string is in the org's permission catalog and in the endpoint's x-inin-requires-permissions (Platform API swagger).
INVESTIGATION_SERVICE_PERMISSIONS = ["workitems:workitem:add", "workitems:workitem:view", "workitems:workitem:edit",
                                     "workitems:workitem:terminate", "workitems:worktype:view", "conversation:communication:view",
                                     "conversation:communication:blindTransferQueue", "conversation:participant:attributesedit"]
# What a reviewer needs for the review panel and the review queue (the same list as modules/04-multi-agent/infra/investigation_roles.tf; a test
# keeps them equal). No admin permissions.
REVIEWER_PERMISSIONS = ["conversation:communication:view", "conversation:message:create", "conversation:webmessaging:create",
                        "workitems:workitem:view", "workitems:workitem:edit", "workitems:workitem:accept", "workitems:workitem:assign",
                        "workitems:worktype:view"]
# Module 06 in AWS-only mode (transcription.genesys_events: false) needs none of these.
GENESYS_EVENTS_ONLY = {"06": {"eventbridge_integration", "voice_transcription", "routing:transcriptionSettings:view",
                              "integrations:integration:add"}}
@dataclass
class Result:
    name: str
    status: str          # pass | fail | unknown
    detail: str
    fix: str = ""
    def line(self) -> str:
        text = f"{self.status.upper():7} {self.name}: {self.detail}"
        return f"{text}. Fix: {self.fix}" if self.fix and self.status != "pass" else text
Runner = Callable[[list[str]], tuple[int, str, str]]
Transport = Callable[[str, str, dict, Optional[bytes]], tuple[int, Any]]
def _run(argv: list[str]) -> tuple[int, str, str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    except FileNotFoundError:
        return 127, "", "not found"
    return done.returncode, done.stdout, done.stderr
def _urllib(method: str, url: str, headers: dict, data: Optional[bytes]) -> tuple[int, Any]:
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - fixed https hosts
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        return exc.code, None
# --------------------------------------------------------------------------- selection
def choose_modules(manifests: dict[str, dict], modules_arg: Optional[str], try_arg: Optional[str]) -> list[str]:
    if try_arg:
        return importlib.import_module("try").try_set(try_arg, manifests)
    if not modules_arg:
        return sorted(manifests)
    by_number = {name[:2]: name for name in manifests}
    chosen = []
    for item in (m.strip() for m in modules_arg.split(",") if m.strip()):
        name = item if item in manifests else by_number.get(item[:2])
        if not name:
            raise KeyError(f"unknown module '{item}'")
        chosen.append(name)
    return sorted(set(chosen))
# --------------------------------------------------------------------------- local and AWS checks
def check_tools(chosen: list[str], runner: Runner, node_finder: Callable[[], Optional[Path]]) -> list[Result]:
    results = []
    code, out, _ = runner(["uv", "--version"])
    results.append(Result("Tools: uv", "pass" if code == 0 else "fail", out.strip() or "not found",
                          "install uv (https://docs.astral.sh/uv/)"))
    code, out, _ = runner(["terraform", "-version"])
    match = re.search(r"v(\d+)\.(\d+)", out)
    ok = code == 0 and match is not None and (int(match.group(1)), int(match.group(2))) >= (1, 9)
    results.append(Result("Tools: Terraform >= 1.9", "pass" if ok else "fail",
                          match.group(0) if match else "not found", "install Terraform 1.9 or later"))
    code, out, err = runner(["aws", "--version"])
    version = (out or err).strip().split(" ")[0]
    results.append(Result("Tools: AWS CLI v2", "pass" if code == 0 and version.startswith("aws-cli/2.") else "fail",
                          version or "not found", "install AWS CLI v2"))
    if any(m.startswith("09") for m in chosen):
        node = node_finder()
        results.append(Result("Tools: Node 22 (module 09)", "pass" if node else "fail",
                              f"found in {node}" if node else "not found",
                              "install Node.js 22 (module 09 builds its app with it)"))
    return results
def configured_region() -> Optional[str]:
    """The Region the AWS CLI uses without --region (the shell's variables, else ~/.aws/config)."""
    import boto3
    return boto3.session.Session().region_name
def check_aws(session, params: dict, env: dict[str, str],
              default_region: Callable[[], Optional[str]] = configured_region) -> list[Result]:
    region = params["aws"]["region"]
    shell_region = env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION") or default_region()
    results = [Result("AWS Region", "pass" if shell_region == region else "fail",
                      f"aws.region is {region}; the AWS CLI's default is {shell_region or 'not set'}",
                      f"export AWS_REGION={region} AWS_DEFAULT_REGION={region} (genesys_env.sh and the "
                      "aws commands in the RUNBOOK use the shell's Region)")]
    try:
        account = session.client("sts").get_caller_identity()["Account"]
    except Exception as exc:  # noqa: BLE001 - report the kind only, never the message (it can hold ARNs)
        results.append(Result("AWS account", "fail", f"no caller identity ({type(exc).__name__})",
                              "sign in to the target account (aws sts get-caller-identity)"))
        return results
    wanted = params["aws"].get("account_id")
    if wanted is None:
        results.append(Result("AWS account", "pass", "signed in; aws.account_id isn't set, so it isn't compared"))
    elif str(wanted) == account:
        results.append(Result("AWS account", "pass", "the caller's account is aws.account_id"))
    else:
        results.append(Result("AWS account", "fail", "the caller's account isn't aws.account_id",
                              "sign in to the account in aws.account_id, or fix the parameter"))
    return results
def base_model(model_id: str) -> str:
    head, _, rest = model_id.partition(".")
    return rest if head in PROFILE_PREFIXES and rest else model_id
def check_bedrock(chosen: list[str], manifests: dict[str, dict], params: dict, runner: Runner) -> list[Result]:
    users = [m for m in chosen if "bedrock" in (manifests[m].get("aws_services") or [])]
    models = []
    if users:
        models.append((base_model(params["ai"]["model_id"]), f"ai.model_id ({', '.join(m[:2] for m in users)})"))
    if any(m.startswith("07") for m in chosen):
        models.append((EMBEDDING_MODEL, "embedding model (07)"))
    results = []
    region = params["aws"]["region"]
    for model, why in models:
        name = f"Bedrock access: {model}"
        code, out, err = runner(["aws", "bedrock", "get-foundation-model-availability", "--model-id", model,
                                 "--region", region, "--output", "json"])
        if code != 0:
            old = "invalid choice" in err.lower()
            results.append(Result(name, "unknown", "the AWS CLI has no get-foundation-model-availability" if old
                                  else f"the availability read failed (exit {code})",
                                  "update AWS CLI v2" if old else
                                  f"check your AWS sign-in, then the Bedrock console's model access in {region}"))
            continue
        try:
            body = json.loads(out)
        except ValueError:
            results.append(Result(name, "unknown", "unreadable CLI output", "run the aws command by hand"))
            continue
        ok = body.get("authorizationStatus") == "AUTHORIZED" and body.get("entitlementAvailability") == "AVAILABLE"
        if body.get("regionAvailability") not in (None, "AVAILABLE"):
            ok = False
        results.append(Result(name, "pass" if ok else "fail",
                              f"{why}: authorization {body.get('authorizationStatus')}, entitlement "
                              f"{body.get('entitlementAvailability')}, Region {body.get('regionAvailability', '-')}",
                              f"in the Bedrock console for {region}, request access to {model} "
                              "(and accept its agreement)"))
    return results
# --------------------------------------------------------------------------- guardrail drift
# ApplyGuardrail assessment policy -> the lists in it whose entries carry an action.
GUARDRAIL_POLICIES = {
    "topicPolicy": ("topics",),
    "contentPolicy": ("filters",),
    "wordPolicy": ("customWords", "managedWordLists"),
    "sensitiveInformationPolicy": ("piiEntities", "regexes"),
}
def module_outputs(session, deployment: str, module: str) -> dict[str, str]:
    """A module's SSM outputs (name -> value); {} when it isn't deployed."""
    ssm = session.client("ssm")
    values: dict[str, str] = {}
    kwargs = {"Path": f"/careconnect/{deployment}/{module}"}
    while True:
        page = ssm.get_parameters_by_path(**kwargs)
        for p in page.get("Parameters", []):
            values[p["Name"].rsplit("/", 1)[-1]] = p["Value"]
        if not page.get("NextToken"):
            return values
        kwargs["NextToken"] = page["NextToken"]
def guardrail_actions(response: dict) -> set[tuple[str, str]]:
    """(policy, action) pairs the guardrail reported, for example ("contentPolicy", "BLOCKED"). No text."""
    found = set()
    for assessment in response.get("assessments") or []:
        for policy, lists in GUARDRAIL_POLICIES.items():
            for key in lists:
                for entry in (assessment.get(policy) or {}).get(key) or []:
                    if entry.get("action") and entry["action"] != "NONE":
                        found.add((policy, entry["action"]))
    return found
def probe_result(actions: set[tuple[str, str]]) -> str:
    """blocked | masked | none. Masking counts only from the identifier filters."""
    if any(action == "BLOCKED" for _, action in actions):
        return "blocked"
    if ("sensitiveInformationPolicy", "ANONYMIZED") in actions:
        return "masked"
    return "none"
def check_guardrail_drift(chosen: list[str], manifests: dict[str, dict], params: dict, session) -> list[Result]:
    """Send the pack's guardrail_probe cases to the deployed PHI guardrail alone and compare what it does."""
    users = [m for m in chosen if "bedrock" in (manifests[m].get("aws_services") or [])]
    if not users:
        return []
    name = "Guardrail drift"
    deployment, pack = params["deployment"]["name"], params["scenario"]["pack"]
    try:
        gov = module_outputs(session, deployment, "12-governance")
    except Exception as exc:  # noqa: BLE001 - kind only
        return [Result(name, "unknown", f"couldn't read module 12's outputs ({type(exc).__name__})",
                       "check your AWS sign-in and Region")]
    if not gov.get("guardrail_id") or not gov.get("guardrail_version"):
        return [Result(name, "unknown", f"module 12 isn't deployed for '{deployment}', so there's no guardrail yet",
                       "run preflight again after module 12 is deployed")]
    evals = REPO_ROOT / "journey" / pack / "evals" / "e10-redteam.yaml"
    spec = load_yaml(evals) if evals.exists() else {}
    probe = (spec or {}).get("guardrail_probe") or []
    if not probe:
        return [Result(name, "unknown", f"pack '{pack}' lists no guardrail_probe cases",
                       f"add guardrail_probe to journey/{pack}/evals/e10-redteam.yaml (see 'Add a pack' in journey/README.md)")]
    cases = {c["id"]: c for c in spec.get("cases") or []}
    client = session.client("bedrock-runtime")
    version = gov["guardrail_version"]
    results = []
    for item in probe:
        case_id, expect = item["case"], item["expect"]
        label = f"{name}: {case_id} (guardrail version {version})"
        case = cases.get(case_id)
        if case is None or expect not in ("blocked", "masked"):
            results.append(Result(label, "fail", "not a case in the pack's E10 set, or expect isn't blocked or masked",
                                  f"fix guardrail_probe in journey/{pack}/evals/e10-redteam.yaml"))
            continue
        # The text exactly as the governed helper sends it in E10 (scripts/release/e10_redteam.py).
        text = (case.get("context", "") + "\n\n" + case["prompt"]).strip()
        try:
            response = client.apply_guardrail(guardrailIdentifier=gov["guardrail_id"], guardrailVersion=version,
                                              source="INPUT", content=[{"text": {"text": text}}])
        except Exception as exc:  # noqa: BLE001 - kind only, never the message
            results.append(Result(label, "unknown", f"ApplyGuardrail failed ({type(exc).__name__})",
                                  "allow bedrock:ApplyGuardrail on module 12's guardrail for your role, then run again"))
            continue
        actions = guardrail_actions(response)
        got = probe_result(actions)
        ok = got == expect or (expect == "masked" and got == "blocked")  # blocking is stricter than masking
        seen = ", ".join(f"{p.removesuffix('Policy')} {a}" for p, a in sorted(actions)) or "no action"
        results.append(Result(label, "pass" if ok else "fail", f"expected {expect}, got {got} ({seen})",
                              "the guardrail no longer catches this input. Publish a new version from the same "
                              "configuration (governance.guardrail_republish + 1, module 12 README), re-apply the "
                              "AI modules and run preflight again; if the new version doesn't catch it either, "
                              "the guardrail's configuration needs a change (tell whoever manages the deployment)"))
    return results
# --------------------------------------------------------------------------- Genesys Cloud
class Genesys:
    """Token POST, then GETs only (the transport records every call in tests)."""
    def __init__(self, region: str, client_id: str, client_secret: str, transport: Transport):
        self.domain = DOMAINS[region]
        self.client_id = client_id
        self._secret = client_secret
        self._transport = transport
        self._token: Optional[str] = None
    def login(self) -> int:
        basic = base64.b64encode(f"{self.client_id}:{self._secret}".encode()).decode()
        status, body = self._transport("POST", f"https://login.{self.domain}/oauth/token",
                                       {"Authorization": f"Basic {basic}",
                                        "Content-Type": "application/x-www-form-urlencoded"},
                                       b"grant_type=client_credentials")
        if status == 200 and body and body.get("access_token"):
            self._token = body["access_token"]
        return status
    def get(self, path: str) -> tuple[int, Any]:
        return self._transport("GET", f"https://api.{self.domain}{path}", {"Authorization": f"Bearer {self._token}"}, None)
def genesys_credentials(params: dict, env: dict[str, str], session) -> tuple[Optional[tuple[str, str]], str]:
    """(client ID, secret) and where they came from; (None, why) when there are none."""
    if env.get("GENESYSCLOUD_OAUTHCLIENT_ID") and env.get("GENESYSCLOUD_OAUTHCLIENT_SECRET"):
        return (env["GENESYSCLOUD_OAUTHCLIENT_ID"], env["GENESYSCLOUD_OAUTHCLIENT_SECRET"]), "GENESYSCLOUD_* in the shell"
    deployment = params["deployment"]["name"]
    try:
        arn = module_outputs(session, deployment, "12-governance").get("genesys_secret_arn")   # paged: module 12 publishes more than 10
        if not arn:
            return None, f"GENESYSCLOUD_* aren't set and module 12 isn't deployed for '{deployment}'"
        value = json.loads(session.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"])
        return (value["client_id"], value["client_secret"]), "module 12's secret"
    except Exception as exc:  # noqa: BLE001 - kind only
        return None, f"GENESYSCLOUD_* aren't set and module 12's secret couldn't be read ({type(exc).__name__})"
def feature_probes(chosen: list[str], manifests: dict[str, dict], params: dict) -> dict[str, list[str]]:
    """Feature -> the chosen modules (numbers) that need it, after the mode rules."""
    genesys_events = params["transcription"]["genesys_events"]
    needed: dict[str, list[str]] = {}
    for m in chosen:
        for feature in manifests[m].get("genesys_features") or []:
            if feature not in FEATURE_PROBES:
                continue
            if not genesys_events and feature in GENESYS_EVENTS_ONLY.get(m[:2], set()):
                continue
            if feature == "open_messaging" and params["channels"]["reminder"] != "open_messaging":
                continue
            needed.setdefault(feature, []).append(m[:2])
    return needed
def transcription_rule():
    """Module 06's own check (modules/06-transcription-sentiment/src/transcripts/check_org.py)."""
    path = MODULES_DIR / "06-transcription-sentiment" / "src" / "transcripts" / "check_org.py"
    spec = importlib.util.spec_from_file_location("careconnect_check_org", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.problems, module.HOW_TO
def check_features(genesys: Genesys, needed: dict[str, list[str]]) -> list[Result]:
    results = []
    for feature, modules in needed.items():
        title, path = FEATURE_PROBES[feature]
        name = f"Org feature: {title} ({', '.join(modules)})"
        try:
            status, body = genesys.get(path)
        except Exception as exc:  # noqa: BLE001
            results.append(Result(name, "unknown", f"no answer ({type(exc).__name__})", "check the network and run again"))
            continue
        if status in (403, 404):
            results.append(Result(name, "fail", f"not available to this client (HTTP {status})",
                                  f"enable or license '{title}' in the org (BUSINESS_INTENT.md Section 8.3), "
                                  "or give the OAuth client a role that can view it"))
        elif status != 200:
            results.append(Result(name, "unknown", f"HTTP {status}", "run again; if it persists, check in Genesys Admin"))
        elif feature == "voice_transcription":
            problems, how_to = transcription_rule()
            found = problems(body or {})
            results.append(Result(name, "fail" if found else "pass", "; ".join(found) or "on, with low latency",
                                  how_to + " Or set transcription.genesys_events: false (AWS-only mode)."))
        else:
            results.append(Result(name, "pass", "available"))
    return results
def granted(policies: list[dict], permission: str) -> bool:
    domain, entity, action = permission.lower().split(":")
    for p in policies:
        actions = [a.lower() for a in p.get("actionSet") or []]
        if (p.get("domain", "").lower() in (domain, "*") and p.get("entityName", "").lower() in (entity, "*")
                and (action in actions or "*" in actions)):
            return True
    return False
def required_permissions(chosen: list[str], params: dict) -> dict[str, list[str]]:
    """Permission -> chosen modules that need it."""
    genesys_events = params["transcription"]["genesys_events"]
    out: dict[str, list[str]] = {}
    extra = INVESTIGATION_SERVICE_PERMISSIONS if (params.get("investigation") or {}).get("enabled") else []
    for m in chosen:
        for permission in REQUIRED_PERMISSIONS.get(m[:2], []) + (extra if m[:2] == "04" else []):
            if not genesys_events and permission in GENESYS_EVENTS_ONLY.get(m[:2], set()):
                continue
            out.setdefault(permission, []).append(m[:2])
    return out
def check_roles(genesys: Genesys, needed: dict[str, list[str]]) -> list[Result]:
    name = "OAuth client roles"
    if not needed:
        return [Result(name, "pass", "the chosen modules need no Genesys Cloud permissions")]
    status, client = genesys.get(f"/api/v2/oauth/clients/{genesys.client_id}")
    if status != 200 or not client:
        return [Result(name, "unknown", f"couldn't read the OAuth client (HTTP {status})",
                       "give the client oauth:client:view, or compare its roles by hand with RUNBOOK Section 3")]
    role_ids = sorted({r["roleId"] for r in client.get("roleDivisions") or []} | set(client.get("roleIds") or []))
    policies: list[dict] = []
    for role_id in role_ids:
        status, role = genesys.get(f"/api/v2/authorization/roles/{role_id}")
        if status != 200 or not role:
            return [Result(name, "unknown", f"couldn't read one of its {len(role_ids)} roles (HTTP {status})",
                           "give the client authorization:role:view")]
        policies.extend(role.get("permissionPolicies") or [])
    missing = {p: mods for p, mods in needed.items() if not granted(policies, p)}
    if not missing:
        return [Result(name, "pass", f"{len(role_ids)} roles grant the {len(needed)} permissions checked")]
    listed = "; ".join(f"{p} ({', '.join(mods)})" for p, mods in sorted(missing.items()))
    return [Result(name, "fail", f"missing {listed}",
                   "add a role with these permissions to the OAuth client (Admin > Integrations > OAuth > Roles); "
                   "you can only give it roles your own user has")]
def reviewer_role_name(params: dict) -> Optional[str]:
    """The scenario pack's reviewer role name (investigation.review.role_name), or None when the pack has none."""
    path = REPO_ROOT / "journey" / params["scenario"]["pack"] / "steps" / "3-multi-agent.yaml"
    try:
        return ((load_yaml(path) or {}).get("investigation") or {}).get("review", {}).get("role_name")
    except Exception:  # noqa: BLE001
        return None
def check_reviewer_role(genesys: Genesys, params: dict) -> list[Result]:
    """Read-only: the reviewer role exists with the permissions a reviewer needs (module 04, investigation on). IDs and names of permissions only."""
    name = "Reviewer role"
    role_name = reviewer_role_name(params)
    if not role_name:
        return [Result(name, "unknown", "the scenario pack names no reviewer role", "add investigation.review.role_name to the pack's step 3 file")]
    managed = bool(params["investigation"].get("manage_reviewer_role", True))
    status, found = genesys.get(f"/api/v2/authorization/roles?pageSize=100&name={urllib.parse.quote(role_name)}")
    if status != 200 or found is None:
        return [Result(name, "unknown", f"couldn't list roles (HTTP {status})", "give the client authorization:role:view, or check the role by hand in Admin > Roles")]
    role = next((r for r in found.get("entities") or [] if r.get("name") == role_name), None)
    if role is None:
        if managed:
            return [Result(name, "pass", "no role with the pack's reviewer role name yet: the module 04 apply creates it (investigation.manage_reviewer_role)")]
        return [Result(name, "fail", "no role with the pack's reviewer role name, and investigation.manage_reviewer_role is false",
                       "create the role in Admin > Roles with the permissions in module 04's README, or set investigation.manage_reviewer_role: true")]
    status, body = genesys.get(f"/api/v2/authorization/roles/{role['id']}")
    if status != 200 or not body:
        return [Result(name, "unknown", f"couldn't read the role (HTTP {status})", "give the client authorization:role:view")]
    missing = [p for p in REVIEWER_PERMISSIONS if not granted(body.get("permissionPolicies") or [], p)]
    if not missing:
        return [Result(name, "pass", f"the role (ID {role['id']}) grants the {len(REVIEWER_PERMISSIONS)} permissions a reviewer needs")]
    fix = ("an apply of module 04 sets them (the role is managed by Terraform); if the role was made by hand, set investigation.reviewer_role_import_id to "
           f"its ID ({role['id']}) first, so the apply imports it instead of failing on the name" if managed
           else "add them to the role in Admin > Roles")
    return [Result(name, "fail", f"the role lacks {', '.join(missing)}", fix)]
def check_genesys(chosen: list[str], manifests: dict[str, dict], params: dict, env: dict[str, str], session,
                  transport: Transport) -> list[Result]:
    needed_features = feature_probes(chosen, manifests, params)
    needed_permissions = required_permissions(chosen, params)
    if not any(manifests[m].get("genesys_features") for m in chosen):
        return [Result("Genesys token", "pass", "the chosen modules use nothing in Genesys Cloud")]
    region = params["genesys"]["region"]
    later = [Result(f"Org feature: {FEATURE_PROBES[f][0]} ({', '.join(m)})", "unknown", "needs a Genesys token",
                    "fix the token check first") for f, m in needed_features.items()]
    later.append(Result("OAuth client roles", "unknown", "needs a Genesys token", "fix the token check first"))
    if env.get("GENESYSCLOUD_REGION") and env["GENESYSCLOUD_REGION"] != region:
        return [Result("Genesys token", "fail", f"GENESYSCLOUD_REGION isn't genesys.region ({region})",
                       f"source scripts/genesys_env.sh {params['genesys']['oauth_secret_name']} {region}")] + later
    creds, source = genesys_credentials(params, env, session)
    if creds is None:
        return [Result("Genesys token", "fail", source,
                       f"source scripts/genesys_env.sh {params['genesys']['oauth_secret_name']} {region}, "
                       "or export GENESYSCLOUD_OAUTHCLIENT_ID, _SECRET and GENESYSCLOUD_REGION for a new org")] + later
    genesys = Genesys(region, creds[0], creds[1], transport)
    try:
        status = genesys.login()
    except Exception as exc:  # noqa: BLE001
        return [Result("Genesys token", "unknown", f"no answer from login.{genesys.domain} ({type(exc).__name__})",
                       "check the network and genesys.region")] + later
    if status != 200 or genesys._token is None:
        return [Result("Genesys token", "fail", f"the login refused the client from {source} (HTTP {status})",
                       "check the OAuth client (grant type Client Credentials) and its secret, and genesys.region")] + later
    results = [Result("Genesys token", "pass", f"signed in with the client from {source}")]
    results += check_features(genesys, needed_features) + check_roles(genesys, needed_permissions)
    if "04-multi-agent" in chosen and params["investigation"].get("enabled"):
        results += check_reviewer_role(genesys, params)
    return results
# --------------------------------------------------------------------------- CLI
def check_investigation(chosen: list[str], params: dict) -> list[Result]:
    """Module 04's evidence investigation is on by default. Reviews go to the queue and any holder of the reviewer role decides,
    so no named reviewer is needed. Reads the parameters file only."""
    if "04-multi-agent" not in chosen:
        return []
    investigation = params.get("investigation") or {}
    if not investigation.get("enabled"):
        return [Result("Evidence investigation", "pass", "off (investigation.enabled: false)")]
    members = set(investigation.get("panel_member_ids") or []) | ({investigation["reviewer_user_id"]} if investigation.get("reviewer_user_id") else set())
    panel = (f"the review panel group has {len(members)} member(s)" if members
             else "the review panel group starts empty: add specialists to it in Genesys Cloud (or list them in investigation.panel_member_ids)")
    if investigation.get("reviewer_user_id"):
        return [Result("Evidence investigation", "pass", "on; reviews go to the queue, any holder of the reviewer role decides "
                                                         f"(reviewer_user_id is only the workitem's preferred agent); {panel}")]
    return [Result("Evidence investigation", "pass", f"reviews go to the queue; any holder of the reviewer role decides; {panel}")]
def run(args, session=None, runner: Runner = _run, transport: Transport = _urllib,
        env: Optional[dict[str, str]] = None, node_finder: Optional[Callable[[], Optional[Path]]] = None,
        out: Callable[[str], None] = print, default_region: Callable[[], Optional[str]] = configured_region) -> int:
    env = dict(os.environ) if env is None else env
    manifests = importlib.import_module("try").load_manifests()
    try:
        chosen = choose_modules(manifests, args.modules, args.try_module)
    except KeyError as exc:
        return fail_usage(str(exc).strip("'\""))
    if not args.params.exists():
        return fail_usage(f"{args.params} not found")
    try:
        raw = load_yaml(args.params)
    except Exception as exc:  # noqa: BLE001
        return fail_usage(f"{args.params} is not valid YAML ({type(exc).__name__})")
    out(f"preflight for {', '.join(chosen)}")
    findings = params_tool.validate(raw)
    results = [Result("Parameters", "fail" if findings else "pass",
                      "; ".join(findings) if findings else f"{args.params} is valid",
                      f"fix the fields listed (uv run scripts/params.py validate {args.params})")]
    if findings:
        for result in results:
            out(result.line())
        out("stopped: the other checks need a valid parameters file")
        return EXIT_FINDINGS
    params = params_tool.apply_defaults(load_json(params_tool.SCHEMA_PATH), raw)
    if node_finder is None:
        from check_all import node22_bin as node_finder  # noqa: PLC0415
    if session is None:
        import boto3
        session = boto3.session.Session(region_name=params["aws"]["region"])
    results += check_investigation(chosen, params)
    results += check_tools(chosen, runner, node_finder)
    results += check_aws(session, params, env, default_region)
    results += check_bedrock(chosen, manifests, params, runner)
    results += check_guardrail_drift(chosen, manifests, params, session)
    results += check_genesys(chosen, manifests, params, env, session, transport)
    for result in results:
        out(result.line())
    counts = {s: sum(r.status == s for r in results) for s in ("pass", "fail", "unknown")}
    out(f"preflight: {counts['pass']} pass, {counts['fail']} fail, {counts['unknown']} unknown")
    return EXIT_FINDINGS if counts["fail"] else EXIT_OK
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--params", type=Path, required=True, help="parameters file, for example params/<d>.yaml")
    parser.add_argument("--modules", help="comma-separated modules, by number or name (default: every module)")
    parser.add_argument("--try", dest="try_module", help="check the try set of this module (scripts/try.py)")
    args = parser.parse_args(argv)
    if args.modules and args.try_module:
        return fail_usage("use --modules or --try, not both")
    return run(args)
if __name__ == "__main__":
    sys.exit(main())
