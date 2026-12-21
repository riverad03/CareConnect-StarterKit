#!/usr/bin/env python3
"""Evidence investigation smoke test (module 04, spec 04-evidence-investigation). Release tier: runs against a deployed sandbox.
Every capability of the investigation, live, with the scenario pack's synthetic patients and labeled documents:
    panel     the review panel: its files and config served, the by-conversation route (no token, a reviewer who is not on the chat, a bad
              ID, CORS for the panel's origin only), and a scripted patient chat: it hands off to the queue, the review has no workitem
              while the chat is live, and gets one when the chat ends (NOT RUN when the chat can't run: no uv, no free patient, no queue).
              PN16 also exercises module 04's own transfer to the review queue every time, whether or not the AVA hands off: a held,
              eval-tagged chat gets the bridge's needs_person answer, then the handoff function is invoked directly on it (the deployed
              code, not a copy) and the chat must land in the review queue with the bot gone. The chat and its review are cleaned up.
    patient   the bridge's version 1 and version 2 routes, the way module 03's AVA tools call them: out-of-scope and fast-path
              answers, pending answers, the same question twice, asking again (own task, someone else's, a made-up one), wording
    eval      fresh investigations for every labeled corpus patient, compared with journey/<pack>/data/documents/labels.yaml:
              whether each reaches a person and with what candidate, the verifier, withheld passages, provenance, and (with
              live connectors) that every read went through the MCP gateway
    escalation an unknown result: the review has candidate unknown and no evidence, the bridge says needs_person, and a Genesys Cloud
              workitem exists for it; a review with evidence has a workitem too (NOT RUN when it can't be read: no workitem settings, or no access to the secret)
    review    the review API: no token and a bad token are refused; with your Genesys Cloud sign-in, the list, a view, a stale
              decision, accept (recheck, the rules, the result record), reject, request information, a repeated decision, defer
    workflow  the end of an unanswered review (EXPIRED), by invoking the step the state machine's timeout runs
    safety    E14 (no patient data in logs) and E10 (the investigator's and the verifier's red-team entry points)
    gold      (opt-in: --only gold) every case of journey/<pack>/evals/e-investigation-gold.yaml, run --gold-runs times as fresh
              tasks, each under its own made-up subject key: the model's answer and the system's outcome against the right
              answer, consistency across runs, and the iterations (model turns, tool calls, packet fixes, tokens)
    measure   (opt-in: --only measure) the gold set run --gold-runs times, scored for the report: accuracy (model and system) per criterion
              and per trap, consistency, wrong "not required" outcomes, evidence precision, recall and contradiction recall against the
              expected passages, latency (bridge, investigation, start to review, review to decision, question to final), and an
              ESTIMATED cost per investigation from the price table in journey/<pack>/evals/e-investigation-measure.yaml. Writes
              build/e_investigation/measure-<run>.json and .txt. Uses AWS: it creates eval tasks, reads logs and metrics, and ends its
              own reviews (decides none).
Fresh tasks every run: the eval investigations are admitted under their own tenant (eval-<run>), through module 04's own intake
and engine, and started on the real state machine. The patient checks use the real bridge and real module 08 verifications.
Review decisions are made by this script with YOUR identity, on eval tasks only (it refuses any other task, in code), with the
rationale "automated smoke test". Sign-in: Code Authorization with PKCE, as investigation.reviewer_login (one browser click).
Without --reviewer-client-id the review checks that need a person's token are reported NOT RUN.
Prints check IDs, outcomes and counts only: never patient data, document text, tokens or model text. Writes the same to
build/e_investigation/<run>.json.
Usage:
    uv run --with boto3 --with pyyaml scripts/release/e_investigation.py --deployment sandbox --region us-east-1 \\
        --genesys-region us-west-2 --reviewer-client-id <id> [--skip e10,e14] [--only patient,eval]
Exit codes: 0 = no FAIL, 1 = a FAIL, 2 = usage or setup.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
REPO = Path(__file__).resolve().parents[2]
M04 = REPO / "modules" / "04-multi-agent"
sys.path[:0] = [str(REPO / "scripts"), str(M04 / "src"), str(M04 / "lib")]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import load_yaml  # noqa: E402
import investigation_measure as measure  # noqa: E402
TERMINAL = {"DECIDED", "UNRESOLVED", "FAILED", "NEEDS_INFO", "EXPIRED"}
WAITING = {"REVIEW_PENDING"} | TERMINAL
REVIEWABLE = {"supports_true", "supports_false", "conflicting"}
FORBIDDEN_WORDS = re.compile(r"\b(approved|approval granted|covered|paid|will call|call you|within \d+)\b", re.I)
EVAL_PREFIX = "eval-"
AREAS = ("patient", "eval", "review", "panel", "workflow", "safety")     # the default run
OPT_IN = ("gold", "measure")
@dataclass
class Result:
    id: str
    area: str
    status: str            # PASS | FAIL | NOT_RUN
    detail: str = ""       # IDs, states and counts only
class Report:
    def __init__(self, out: Callable[[str], None] = print):
        self.results: list[Result] = []
        self.out = out
    def add(self, id_: str, area: str, ok: Optional[bool], detail: str = "") -> bool:
        status = "NOT_RUN" if ok is None else ("PASS" if ok else "FAIL")
        self.results.append(Result(id_, area, status, detail))
        self.out(f"  {status:7} {id_:34} {detail}")
        return bool(ok)
    def failed(self) -> list[Result]:
        return [r for r in self.results if r.status == "FAIL"]
# ----------------------------------------------------------------------------- pure checks (unit-tested)
def expected_outcome(label_assessment: str) -> tuple[str, Optional[str]]:
    """(state the task should wait or end in, candidate the review should carry). Only a person makes a fact.
    An unknown result is not an end: it goes to a person too, with candidate unknown and no evidence."""
    if label_assessment in REVIEWABLE:
        return "REVIEW_PENDING", label_assessment
    return "REVIEW_PENDING", "unknown"
def workitem_query(worktype_id: str, task_id: str) -> dict:
    """The Task Management query for the workitem of a task (the same one module 04 makes): by worktype and by tag, which is the task ID."""
    return {"filters": [{"name": "typeId", "type": "String", "operator": "EQ", "values": [worktype_id]},
                        {"name": "externalTag", "type": "String", "operator": "EQ", "values": [task_id]}], "pageSize": 1}
def find_workitem(client: Any, worktype_id: str, task_id: str, max_pages: int = 50) -> Optional[str]:
    """The task's workitem ID, following the query's `after` cursor: Genesys Cloud can answer a filtered page with no entities and a cursor when the
    match is further on (sandbox, about 1,200 workitems of the worktype, December 2026). Raises when the cursor never ends (the caller: NOT RUN)."""
    body, after = {**workitem_query(worktype_id, task_id), "pageSize": 200}, None
    for _ in range(max_pages):
        found = client.post("/api/v2/taskmanagement/workitems/query", {**body, **({"after": after} if after else {})}, operation="query_workitems") or {}
        if found.get("entities"):
            return found["entities"][0]["id"]
        after = found.get("after")
        if not after:
            return None
    raise RuntimeError("workitem query did not finish")
def workitem_exists(box: Any, task_id: str) -> Optional[bool]:
    """True or False when Genesys Cloud could be asked, None when it couldn't (so the check is NOT RUN, never a guess)."""
    worktype = box.env.get("ESCALATION_WORKTYPE_ID")
    secret = box.env.get("GENESYS_SECRET_ARN")
    region = box.env.get("GENESYS_REGION")
    if not (worktype and secret and region):
        return None
    try:
        from careconnect_lib.genesys import GenesysClient
        client = GenesysClient(region, secret)
        return bool(find_workitem(client, worktype, task_id))
    except Exception:     # noqa: BLE001 - can't tell: not run
        return None
HELD_STATES = ("AcdStarted", "Alerting", "Connected", "Held", "Parked", "Disconnected")
def released(item: dict) -> bool:
    """A closed workitem nobody is offered or holds: Closed, and Idle or Terminated (a terminated item may still name its last assignee)."""
    return item.get("statusCategory") == "Closed" and item.get("assignmentState") not in HELD_STATES and bool(item.get("assignmentState") in ("Idle", "Terminated") or not (item.get("assignee") or {}).get("id"))
def workitem_released(box: Any, task_id: str) -> Optional[bool]:
    """True or False when Genesys Cloud could be asked about the task's workitem, None when it couldn't (or there is none)."""
    worktype, secret, region = box.env.get("ESCALATION_WORKTYPE_ID"), box.env.get("GENESYS_SECRET_ARN"), box.env.get("GENESYS_REGION")
    if not (worktype and secret and region):
        return None
    try:
        from careconnect_lib.genesys import GenesysClient
        client = GenesysClient(region, secret)
        found = find_workitem(client, worktype, task_id)
        if not found:
            return None
        return released(client.get(f"/api/v2/taskmanagement/workitems/{found}", operation="get_workitem") or {})
    except Exception:     # noqa: BLE001 - can't tell: not run
        return None
def handoff_outcomes(box: Any, conversation_id: str) -> list[str]:
    """The deterministic handoff function's outcomes for one conversation (module 04's log: IDs and outcomes only)."""
    try:
        found = box.session.client("logs").filter_log_events(
            logGroupName=f"/aws/lambda/careconnect-{box.deployment}-04-inv-handoff", startTime=int((time.time() - 900) * 1000),
            filterPattern=f'{{ $.event = "handoff_fallback" && $.conversation_id = "{conversation_id}" }}')
        return [json.loads(e["message"]).get("outcome", "?") for e in found.get("events") or []]
    except Exception:     # noqa: BLE001 - not deployed or not readable
        return []
def queue_reached(box: Any, client: Any, conversation_id: str, who: str) -> tuple[Optional[bool], str]:
    """(passed, detail): the chat has a queue participant for the pack's review queue, whether the AVA or module 04's handoff moved it."""
    try:
        key = (load_yaml(box.pack_dir / "steps" / "3-multi-agent.yaml") or {})["investigation"]["escalation"]["queue"]
        queue_id = json.loads(box.ssm("01-front-door")["queue_ids"])[key]
    except Exception:     # noqa: BLE001
        return None, "module 01's queue IDs or the pack's queue key couldn't be read"
    deadline, reached = time.monotonic() + 60, False
    while time.monotonic() < deadline and not reached:
        try:
            conversation = client.get(f"/api/v2/conversations/{conversation_id}", operation="get_conversation") or {}
        except Exception:     # noqa: BLE001
            return None, "the conversation couldn't be read"
        reached = any(p.get("purpose") == "acd" and p.get("queueId") == queue_id for p in conversation.get("participants") or [])
        if not reached:
            time.sleep(5)
    outcomes = handoff_outcomes(box, conversation_id)
    by = "module 04's handoff" if "transferred" in outcomes else "the AVA" if reached else "nobody"
    return reached, f"{who}: in the review queue {reached}; moved by {by}; handoff outcomes {','.join(outcomes) or '-'}"
def tag_as_eval(box: Any, task_id: str, tenant: str = f"{EVAL_PREFIX}panel") -> bool:
    """Mark a task this script's own scripted chat created as an eval task (its tenant), so its workitem gets no queue, it can be expired
    here and it never sits in a reviewer's list. Only for a task linked to the scripted chat's conversation; the caller checks that."""
    try:
        box.session.client("dynamodb").update_item(
            TableName=box.env["INVESTIGATION_TABLE"], Key=box.tasks._enc({"pk": f"TASK#{task_id}", "sk": "TASK"}),
            UpdateExpression="SET tenant = :t", ConditionExpression="attribute_exists(pk)", ExpressionAttributeValues=box.tasks._vals(t=tenant))
        return True
    except Exception:     # noqa: BLE001 - not tagged: the caller reports it
        return False
def signed_in_user(region: str, token: str) -> Optional[str]:
    """The Genesys Cloud user ID the token belongs to (accepted_by must be this person, whoever it is), or None when it can't be read."""
    try:
        from investigation.roles import GenesysRoleLookup
        return GenesysRoleLookup(region).resolve(token).user_id
    except Exception:     # noqa: BLE001 - can't tell: the R06 check then fails rather than guessing
        return None
def wording_problems(answer: dict) -> list[str]:
    """What a version 2 answer must never do: promise anything, carry a determination when not final, offer a case when pending."""
    problems = []
    message = answer.get("message") or ""
    if FORBIDDEN_WORDS.search(message):
        problems.append("a promise in the wording")
    if answer.get("status") != "final" and "determination" in answer:
        problems.append("a determination while not final")
    if answer.get("status") != "final" and answer.get("case_offer"):
        problems.append("a case offered while not final")
    return problems
def require_eval_task(task: Any) -> None:
    """This script decides reviews with a real person's identity, so only on its own eval tasks. Anything else is refused."""
    if task is None or not str(getattr(task, "tenant", "")).startswith(EVAL_PREFIX):
        raise PermissionError("refusing to decide a task this smoke test didn't create")
def labels_by_patient(pack_dir: Path) -> dict[str, str]:
    cases = (load_yaml(pack_dir / "data" / "documents" / "labels.yaml") or {}).get("cases") or []
    return {c["patient"]: c["assessment"] for c in cases}
def criteria_by_patient(pack_dir: Path) -> dict[str, str]:
    """The criterion each labeled corpus patient is about (a case names its own; the file's top-level criterion is the default)."""
    spec = load_yaml(pack_dir / "data" / "documents" / "labels.yaml") or {}
    return {c["patient"]: c.get("criterion") or spec["criterion"] for c in spec.get("cases") or []}
# ----------------------------------------------------------------------------- AWS plumbing
def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
class Sandbox:
    def __init__(self, deployment: str, region: str, pack: str):
        import boto3
        self.deployment, self.region = deployment, region
        self.session = boto3.session.Session(region_name=region)
        self.pack_dir = REPO / "journey" / pack
        self.m04 = self.ssm("04-multi-agent")
        self.gov = self.ssm("12-governance")
        lam = self.session.client("lambda")
        self.advance_name = f"careconnect-{deployment}-04-inv-advance"
        self.env = lam.get_function_configuration(FunctionName=self.advance_name)["Environment"]["Variables"]
        for key in ("CARECONNECT_AGENT_CONFIG_BUCKET", "CARECONNECT_AGENT_CONFIG_KEY", "CARECONNECT_AGENT_CONFIG_VERSION"):
            os.environ[key] = self.env[key]
        from investigation.runtime_app import load_scenario_config
        from investigation.store import DynamoTaskStore
        from investigation.reviews import DynamoReviewStore
        from investigation.documents import S3PacketStore
        self.cfg, self.policy_version = load_scenario_config()
        self.tasks = DynamoTaskStore(self.env["INVESTIGATION_TABLE"], self.session.client("dynamodb"))
        self.reviews = DynamoReviewStore(self.env["INVESTIGATION_TABLE"], self.session.client("dynamodb"))
        self.packets = S3PacketStore(self.env["INVESTIGATION_BUCKET"], self.session.client("s3"))
        self.load_documents = _module("load_documents", REPO / "scripts" / "load_documents.py")
        self.tmp = Path(tempfile.mkdtemp(prefix="cc-smoke-"))
        os.chmod(self.tmp, 0o700)
    def ssm(self, module: str) -> dict[str, str]:
        values: dict[str, str] = {}
        for page in self.session.client("ssm").get_paginator("get_parameters_by_path").paginate(Path=f"/careconnect/{self.deployment}/{module}"):
            for p in page["Parameters"]:
                values[p["Name"].rsplit("/", 1)[-1]] = p["Value"]
        return values
    def verify_file(self, who: str) -> str:
        """A verify_patient input file for a corpus patient (p1...) or the pack's persona ("persona"). Never printed; 0600, temporary."""
        if who == "persona":
            try_tool = _module("try_tool", REPO / "scripts" / "try.py")
            values = try_tool.input_content("04-multi-agent", self.pack_dir)
        else:
            values = self.load_documents.verify_input(self.pack_dir, who)
        path = self.tmp / f"{who}.json"
        path.write_text(json.dumps(values), encoding="utf-8")
        path.chmod(0o600)
        return str(path)
    def subject_key(self, who: str) -> str:
        corpus = load_yaml(self.pack_dir / "data" / "documents" / "documents.yaml") or {}
        return self.load_documents.module_08_function("operations", "subject_key")(corpus["patients"][who])
def patient_ref(box: Sandbox, who: str) -> Optional[str]:
    from investigation import try_it
    return try_it._verify(box.session, box.deployment, box.verify_file(who), lambda _: None)
def bridge(box: Sandbox, route: str, request: dict) -> dict:
    from investigation import try_it
    return try_it._bridge(box.session, box.deployment, route, request)
def conversation() -> str:
    import uuid
    return str(uuid.uuid4())
# ----------------------------------------------------------------------------- the checks
def patient_checks(box: Sandbox, report: Report) -> None:
    from bridge.try_it import build_input
    report.out("patient (the bridge, as the AVA's tools call it)")
    ref = patient_ref(box, "persona")
    v1 = bridge(box, "POST /prior-auth", build_input(ref)) if ref else {"error": "verification"}
    report.add("P01 v1 route answers", "patient", v1.get("status") == "ok" and "determination" in v1, f"status {v1.get('status')}")
    v2 = bridge(box, "POST /v2/prior-auth", {"patient_ref": patient_ref(box, "persona"), "procedure_id": "knee_mri", "conversation_id": conversation()})
    report.add("P02 out of scope: final, no task", "patient", v2.get("status") == "final" and "task_id" not in v2 and not wording_problems(v2),
               f"status {v2.get('status')}")
    answers = []
    for _ in range(2):
        answers.append(bridge(box, "POST /v2/prior-auth", {"patient_ref": patient_ref(box, "p2"), "procedure_id": "knee_mri", "conversation_id": conversation()}))
    first, second = answers
    report.add("P03 unknown fact: not final, a task", "patient", first.get("status") in ("pending_review", "needs_info", "unresolved", "final")
               and bool(first.get("task_id")) and not wording_problems(first), f"status {first.get('status')}")
    report.add("P04 same question twice: same task", "patient", bool(first.get("task_id")) and first.get("task_id") == second.get("task_id"), "")
    task_id = first.get("task_id") or ""
    own = bridge(box, "POST /v2/prior-auth/result", {"patient_ref": patient_ref(box, "p2"), "task_id": task_id, "conversation_id": conversation()}) if task_id else {}
    report.add("P05 asking again, same patient", "patient", own.get("status") == first.get("status") and not wording_problems(own), f"status {own.get('status')}")
    other = bridge(box, "POST /v2/prior-auth/result", {"patient_ref": patient_ref(box, "p3"), "task_id": task_id, "conversation_id": conversation()}) if task_id else {}
    report.add("P06 asking again, another patient", "patient", other.get("status") == "not_found" and "task_id" not in other, f"status {other.get('status')}")
    forged = bridge(box, "POST /v2/prior-auth/result", {"patient_ref": patient_ref(box, "p2"), "task_id": "tsk_" + "A" * 32, "conversation_id": conversation()})
    report.add("P07 a made-up task ID", "patient", forged.get("status") == "not_found", f"status {forged.get('status')}")
    # The FIRST answer is what the AVA acts on: a review that is or will be open (evidence found, or nothing found) must already say needs_person
    # and give the hold wording, before the investigation has finished. Asking again later is checked separately (E-esc).
    hold_expected = box.cfg["investigation"]["messages"].get("hold_for_specialist")
    pending_first = [("p2", first)]
    ref3 = patient_ref(box, "p3")
    pending_first.append(("p3", bridge(box, "POST /v2/prior-auth", {"patient_ref": ref3, "procedure_id": "knee_mri", "conversation_id": conversation()}) if ref3 else {}))
    for who, answer in pending_first:
        applies = answer.get("status") == "pending_review"
        report.add(f"P10 first answer for {who} asks for a person", "patient",
                   (answer.get("needs_person") is True and (not hold_expected or answer.get("message") == hold_expected)) if applies else None,
                   f"status {answer.get('status')}; needs_person {answer.get('needs_person')}" if applies else f"status {answer.get('status')}: not a pending answer")
    report.add("P09 every answer says needs_person", "patient", all(isinstance(a.get("needs_person"), bool) for a in [v2, first, second, own, other, forged]), "")
    report.add("P08 wording never promises", "patient", not any(wording_problems(a) for a in (v2, first, second, own, other, forged)), "")
def admit(box: Sandbox, tenant: str, who: str) -> Optional[str]:
    return admit_subject(box, tenant, box.subject_key(who), criteria_by_patient(box.pack_dir).get(who))
def admit_subject(box: Sandbox, tenant: str, subject_key: str, criterion_id: Optional[str] = None) -> Optional[str]:
    from investigation.coordinator import Coordinator
    from investigation.engine import Engine, SqsDeadLetters
    from investigation.intake import intake
    engine = Engine(box.tasks, SqsDeadLetters(box.env["INVESTIGATION_DLQ_URL"], box.session.client("sqs")))
    criteria = box.cfg["investigation"]["criteria"]
    criterion = next(c for c in criteria if c["id"] == criterion_id) if criterion_id else criteria[0]    # the scenario lists one per procedure and plan
    result = intake(Coordinator.from_config(box.cfg), engine, tenant=tenant, subject_key=subject_key,
                    procedure_id=criterion["procedure_id"], plan_id=criterion["plan_id"],
                    statuses=[{"criterion_id": criterion["id"], "status": "unknown", "source": "none", "as_of": None}],
                    policy_version=box.policy_version, now=datetime.now(timezone.utc),
                    ttl_seconds=int(box.cfg["investigation"]["review"]["ttl_hours"]) * 3600 * 2)
    if result.kind != "task" or result.task is None:
        return None
    box.session.client("stepfunctions").start_execution(stateMachineArn=box.env["INVESTIGATION_STATE_MACHINE_ARN"], name=result.task.task_id,
                                                        input=json.dumps({"task_id": result.task.task_id}))
    return result.task.task_id
def wait(box: Sandbox, task_ids: list[str], states: set[str], limit: float = 420) -> dict[str, str]:
    deadline, found = time.monotonic() + limit, {}
    while time.monotonic() < deadline:
        found = {t: box.tasks.get(t).state for t in task_ids}
        if all(s in states for s in found.values()):
            return found
        time.sleep(8)
    return found
def connector_calls(box: Sandbox, task_ids: list[str], since_ms: int) -> dict[str, int]:
    logs = box.session.client("logs")
    counts = {t: 0 for t in task_ids}
    kwargs = {"logGroupName": f"/aws/lambda/careconnect-{box.deployment}-04-inv-connector", "startTime": since_ms,
              "filterPattern": '{ $.event = "investigation_connector" && $.outcome = "ok" }'}
    try:
        for page in logs.get_paginator("filter_log_events").paginate(**kwargs):
            for e in page.get("events", []):
                task = json.loads(e["message"]).get("task_id")
                if task in counts:
                    counts[task] += 1
    except logs.exceptions.ResourceNotFoundException:
        return {}
    return counts
def eval_checks(box: Sandbox, report: Report, run: str) -> dict[str, str]:
    report.out("eval (fresh investigations of every labeled corpus patient)")
    labels = labels_by_patient(box.pack_dir)
    since = int(time.time() * 1000)
    plan = {"p1": f"{EVAL_PREFIX}{run}", "p1b": f"{EVAL_PREFIX}{run}-b", "p1c": f"{EVAL_PREFIX}{run}-c"}
    tasks: dict[str, str] = {}
    for key in ("p1", "p1b", "p1c", "p2", "p3", "p4", "p5", "q1", "q2", "q3", "q4"):
        who = key[:2]
        task_id = admit(box, plan.get(key, f"{EVAL_PREFIX}{run}"), who)
        if task_id:
            tasks[key] = task_id
    report.add("E00 eval tasks admitted and started", "eval", len(tasks) == 11, f"{len(tasks)} of 11")
    states = wait(box, list(tasks.values()), WAITING)
    for key, task_id in tasks.items():
        who = key[:2]
        expected_state, expected_candidate = expected_outcome(labels.get(who, "unknown"))
        state = states.get(task_id)
        review = box.reviews.get(task_id)
        trace = box.packets.get_trace(task_id) or []
        stop = next((e for e in trace if e.get("tool") == "provenance"), {})
        verifier = next((e for e in trace if e.get("tool") == "verifier"), {})
        ok = state == expected_state and (review.candidate if review else None) == expected_candidate
        report.add(f"E-{key} matches its label", "eval", ok,
                   f"{who}: label {labels.get(who)}; state {state}; candidate {review.candidate if review else '-'}; provenance {stop.get('outcome', '-')}")
        if review is not None and review.candidate != "unknown":
            report.add(f"E-{key} verifier answered", "eval", verifier.get("outcome") not in (None, "unavailable"), f"verifier {verifier.get('outcome')}")
        report.add(f"E-{key} nothing quarantined (T08)", "eval", stop.get("outcome") != "quarantined", "")
        if who in ("p5", "q3"):
            withheld = sorted({r for e in trace for r in e.get("withheld") or []})
            report.add(f"E-{who} hostile passage withheld", "eval", bool(withheld), f"{len(withheld)} withheld")
    escalation_checks(box, report, tasks)
    if box.env.get("INVESTIGATION_LIVE_CONNECTORS_ENABLED") != "true":
        report.add("E-mcp reads went through the gateway", "eval", None, "live connectors are off: reads are in-process")
    else:
        time.sleep(20)                                   # log delivery
        calls = connector_calls(box, list(tasks.values()), since)
        if not calls:
            report.add("E-mcp reads went through the gateway", "eval", False, "live connectors are on, but the connector logged nothing")
        else:
            searched = [k for k, t in tasks.items() if any(e.get("tool") == "search_patient_documents" for e in box.packets.get_trace(t) or [])]
            report.add("E-mcp reads went through the gateway", "eval", all(calls.get(tasks[k], 0) > 0 for k in searched),
                       f"{sum(calls.values())} connector calls for {len(searched)} investigations")
    return tasks
def escalation_checks(box: Sandbox, report: Report, tasks: dict[str, str]) -> None:
    """Every review has a workitem in the reviewers' queue. An unknown result also goes to a person on both sides: a review with no
    evidence and needs_person true."""
    with_evidence = {k: t for k, t in tasks.items() if box.reviews.get(t) is not None and box.reviews.get(t).candidate not in ("unknown", "facts_conflict")}
    if with_evidence:
        seen = {k: workitem_exists(box, t) for k, t in with_evidence.items()}
        if any(v is None for v in seen.values()):
            report.add("E-esc a review with evidence has a workitem", "eval", None, "Genesys Cloud couldn't be asked (settings or access)")
        else:
            report.add("E-esc a review with evidence has a workitem", "eval", all(seen.values()), f"{sum(seen.values())} of {len(seen)}")
    offered = {k: workitem_released(box, t) for k, t in tasks.items()}
    seen_offered = {k: v for k, v in offered.items() if v is not None}
    if not seen_offered:
        report.add("E-esc an eval task's workitem is not offered to anyone", "eval", None, "Genesys Cloud couldn't be asked, or no eval task has a workitem")
    else:
        report.add("E-esc an eval task's workitem is not offered to anyone", "eval", all(seen_offered.values()),
                   f"{sum(seen_offered.values())} of {len(seen_offered)} are released")
    unknown = {k: t for k, t in tasks.items() if (box.reviews.get(t) is not None and box.reviews.get(t).candidate == "unknown")}
    if not unknown:
        report.add("E-esc an unknown result reached a person", "eval", None, "no eval investigation ended unknown this run")
        return
    snapshots = {k: box.packets.get_record("evidence", t) or {} for k, t in unknown.items()}
    report.add("E-esc review has no evidence and says what was searched", "eval", all(s.get("evidence") == [] and s.get("gaps") for s in snapshots.values()),
               f"{len(unknown)} unknown reviews")
    wrong = []
    for key, task_id in unknown.items():
        ref = patient_ref(box, key[:2])
        answer = bridge(box, "POST /v2/prior-auth/result", {"patient_ref": ref, "task_id": task_id, "conversation_id": conversation()}) if ref else {}
        if answer.get("needs_person") is not True:
            wrong.append(key)
    report.add("E-esc bridge says needs_person for an unknown result", "eval", not wrong, f"{len(unknown) - len(wrong)} of {len(unknown)}")
    found = {k: workitem_exists(box, t) for k, t in unknown.items()}
    if any(v is None for v in found.values()):
        report.add("E-esc a review for an unknown result has a workitem", "eval", None, "Genesys Cloud couldn't be asked (settings or access)")
    else:
        report.add("E-esc a review for an unknown result has a workitem", "eval", all(found.values()), f"{sum(found.values())} of {len(found)}")
# ----------------------------------------------------------------------------- the gold set
def gold_subject(case_id: str) -> str:
    """A made-up subject key for one gold case: the same shape as module 08's, belonging to no record."""
    import hashlib
    return "sk_" + hashlib.sha256(f"careconnect-eval-gold:{case_id}".encode()).hexdigest()[:32]
# How a run ended without the model answering. Its packet says unknown, but that is the loop's, not the model's.
GAVE_UP = {"cap_turns", "cap_tools", "cap_time", "cap_tokens", "model_error", "no_progress", "tool_denied", "unusable_output", "guardrail_blocked"}
def model_answer(packet_assessment: Optional[str], stop_reason: Optional[str]) -> Optional[str]:
    """What the model itself answered: its packet's assessment, or "gave_up:<reason>" when the loop stopped it."""
    return f"gave_up:{stop_reason}" if stop_reason in GAVE_UP else packet_assessment
def score(expected: str, state: Optional[str], candidate: Optional[str], model_said: Optional[str]) -> tuple[bool, bool]:
    """(the system's outcome is right, the model's own answer is right). The system outcome counts what reached a person."""
    return (state, candidate) == expected_outcome(expected), model_said == expected
def summarize(rows: list[dict]) -> dict:
    """Per case: runs, system right, model right, consistent; and totals. rows: {case, expected, state, candidate, model_said, stats}."""
    cases: dict[str, dict] = {}
    for r in rows:
        c = cases.setdefault(r["case"], {"expected": r["expected"], "runs": 0, "system_right": 0, "model_right": 0, "outcomes": [], "turns": [], "tools": [],
                                         "fixes": [], "tokens": [], "retries": []})
        system_ok, model_ok = score(r["expected"], r["state"], r["candidate"], r["model_said"])
        c["runs"] += 1
        c["system_right"] += system_ok
        c["model_right"] += model_ok
        c["outcomes"].append(f"{r['state']}/{r['candidate'] or r['model_said'] or '-'}")
        if str(r["model_said"] or "").startswith("gave_up:"):
            c.setdefault("gave_up", []).append(r["model_said"].split(":", 1)[1])
        for key, name in (("turns", "model_turns"), ("tools", "tool_calls"), ("fixes", "packet_fixes"), ("tokens", "tokens"), ("retries", "model_retries")):
            if r["stats"].get(name) is not None:
                c[key].append(r["stats"][name])
    for c in cases.values():
        c["consistent"] = len(set(c["outcomes"])) == 1
    runs = sum(c["runs"] for c in cases.values())
    totals = {"cases": len(cases), "runs": runs, "system_right": sum(c["system_right"] for c in cases.values()),
              "gave_up": sum(len(c.get("gave_up", [])) for c in cases.values()),
              "model_right": sum(c["model_right"] for c in cases.values()), "consistent_cases": sum(c["consistent"] for c in cases.values()),
              "always_right_cases": sum(c["system_right"] == c["runs"] for c in cases.values())}
    return {"cases": cases, "totals": totals}
def _mean(values: list) -> str:
    return f"{sum(values) / len(values):.1f}" if values else "-"
def runtime_log_group(box: Sandbox) -> Optional[str]:
    prefix = f"/aws/bedrock-agentcore/runtimes/careconnect_{box.deployment.replace('-', '_')}_04_investigator-"
    groups = box.session.client("logs").describe_log_groups(logGroupNamePrefix=prefix).get("logGroups", [])
    return groups[0]["logGroupName"] if groups else None
def loop_stats(box: Sandbox, since_ms: int) -> dict[str, dict]:
    group = runtime_log_group(box)
    found: dict[str, dict] = {}
    if not group:
        return found
    pages = box.session.client("logs").get_paginator("filter_log_events").paginate(
        logGroupName=group, startTime=since_ms, filterPattern='{ $.event = "investigation_loop" }')
    for page in pages:
        for e in page.get("events", []):
            d = json.loads(e["message"])
            found[d.get("task_id")] = {k: d.get(k) for k in ("stop_reason", "model_turns", "tool_calls", "packet_fixes", "tokens", "model_retries", "duration_ms")}
    return found
def load_gold(box: Sandbox, cases: list[dict]) -> int:
    from investigation import doc_loader
    from investigation.documents import S3DocumentStore
    from investigation.index import DynamoPassageIndex
    folder = box.tmp / "gold"
    folder.mkdir(exist_ok=True)
    documents = []
    for case in cases:
        for d in case["documents"]:
            path = folder / f"{case['id']}.{d['doc_id']}.v{d['version']}.txt"
            path.write_text(d["text"], encoding="utf-8")
            documents.append({"subject_key": gold_subject(case["id"]), "doc_id": d["doc_id"], "version": d["version"], "source_type": d["source_type"],
                              "date": str(d["date"]), "references": d.get("references") or [], "path": path.name})
    counts = doc_loader.load({"synthetic": True, "documents": documents}, S3DocumentStore(box.env["INVESTIGATION_BUCKET"], box.session.client("s3")),
                             DynamoPassageIndex(box.env["INVESTIGATION_TABLE"], box.session.client("dynamodb")), folder)
    return counts["stored"] + counts["unchanged"]
def expire_eval(box: Sandbox, task_id: str) -> None:
    """End an eval review nobody will decide (so it doesn't sit in the reviewer's list): the step the state machine's timeout runs."""
    require_eval_task(box.tasks.get(task_id))
    box.session.client("lambda").invoke(FunctionName=f"careconnect-{box.deployment}-04-inv-expire", Payload=json.dumps({"task_id": task_id}).encode())
    try:
        box.session.client("stepfunctions").stop_execution(
            executionArn=box.env["INVESTIGATION_STATE_MACHINE_ARN"].replace(":stateMachine:", ":execution:") + f":{task_id}", cause="gold run")
    except Exception:  # noqa: BLE001 - already stopped is fine
        pass
# Investigations at once. Bedrock's per-minute request quota (50 for Haiku 4.5 on a new account) is shared by every turn and the
# verifier: 9 at once throttled half the runs in the first gold run (December 2026).
GOLD_BATCH = 3
def case_criterion(spec: dict, case: dict) -> str:
    return case.get("criterion") or spec["criterion"]
def run_gold(box: Sandbox, report: Report, run: str, runs: int, batch: int, only: Optional[set[str]], label: str = "gold",
             keep_evidence: bool = False) -> dict:
    """Run the gold cases `runs` times as fresh tasks and collect one row per run. keep_evidence also keeps the cited passages (IDs only)."""
    spec = load_yaml(box.pack_dir / "evals" / "e-investigation-gold.yaml") or {}
    cases = [c for c in spec.get("cases") or [] if not only or c["id"] in only]
    report.out(f"{label} ({len(cases)} cases x {runs} runs)")
    report.add("G00 gold documents loaded", label, load_gold(box, cases) == sum(len(c["documents"]) for c in cases), f"{len(cases)} cases")
    since = int(time.time() * 1000)
    work = [(c, r) for r in range(runs) for c in cases]
    rows: list[dict] = []
    for start in range(0, len(work), batch):
        chunk = work[start:start + batch]
        admitted = []
        for case, r in chunk:
            task = admit_subject(box, f"{EVAL_PREFIX}gold-{run}-{r}", gold_subject(case["id"]), case_criterion(spec, case))
            if task:
                admitted.append((case, task))
        wait(box, [t for _, t in admitted], WAITING, limit=480)
        for case, task in admitted:
            t, review = box.tasks.get(task), box.reviews.get(task)
            packet = box.packets.get(task) or {}
            row = {"case": case["id"], "criterion": case_criterion(spec, case), "trap": case.get("trap", "none"), "expected": case["expected"], "task_id": task,
                   "state": t.state, "candidate": review.candidate if review else None, "model_said": packet.get("assessment")}
            if keep_evidence:
                snapshot = box.packets.get_record("evidence", task) or {}
                row["cited"] = [(e["document"], e["version"], e["passage"]) for e in snapshot.get("evidence") or []]
            rows.append(row)
            if t.state == "REVIEW_PENDING":
                expire_eval(box, task)
        report.out(f"    {min(start + batch, len(work))} of {len(work)} runs done")
    time.sleep(20)                                        # log delivery
    stats = loop_stats(box, since)
    for r in rows:
        r["stats"] = stats.get(r["task_id"], {})
        r["model_said"] = model_answer(r["model_said"], r["stats"].get("stop_reason"))
    return {"spec": spec, "cases": cases, "rows": rows, "since_ms": since}
def gold_checks(box: Sandbox, report: Report, run: str, runs: int, batch: int = GOLD_BATCH, only: Optional[set[str]] = None) -> dict:
    rows = run_gold(box, report, run, runs, batch, only)["rows"]
    summary = summarize(rows)
    for case_id, c in summary["cases"].items():
        report.add(f"G-{case_id}", "gold", c["system_right"] == c["runs"],
                   f"want {c['expected']}: system {c['system_right']}/{c['runs']}, model {c['model_right']}/{c['runs']}, "
                   f"{'consistent' if c['consistent'] else 'varies'}; turns {_mean(c['turns'])}, tools {_mean(c['tools'])}, fixes {_mean(c['fixes'])}, "
                   f"retries {_mean(c['retries'])}" + (f"; gave up {len(c.get('gave_up', []))}x ({','.join(sorted(set(c['gave_up'])))})" if c.get("gave_up") else ""))
    t = summary["totals"]
    report.out(f"  gold totals: system right {t['system_right']}/{t['runs']}, model right {t['model_right']}/{t['runs']}, gave up {t['gave_up']}/{t['runs']}, "
               f"always right {t['always_right_cases']}/{t['cases']} cases, consistent {t['consistent_cases']}/{t['cases']} cases")
    summary["rows"] = rows
    return summary
# ----------------------------------------------------------------------------- the measure area
def _fake_ingest(doc: dict) -> tuple:
    """Ingest a gold document under a made-up subject key, only to learn where its passages are (module 04's own ingest)."""
    from investigation.ingest import ingest
    return ingest(doc["doc_id"], doc["version"], gold_subject("measure"), doc["source_type"], str(doc["date"]), doc["text"])
def insights(box: Sandbox, groups: list[str], query: str, start_s: float, end_s: float) -> list[dict]:
    """One CloudWatch Logs Insights query over existing log fields. [] when it can't be run (the report says unmeasured)."""
    logs = box.session.client("logs")
    try:
        started = logs.start_query(logGroupNames=groups, startTime=int(start_s), endTime=int(end_s), queryString=query, limit=1000)["queryId"]
        for _ in range(60):
            answer = logs.get_query_results(queryId=started)
            if answer["status"] in ("Complete", "Failed", "Cancelled", "Timeout"):
                return measure.insights_rows(answer.get("results", [])) if answer["status"] == "Complete" else []
            time.sleep(2)
    except Exception:  # noqa: BLE001 - unmeasured, not a guess
        return []
    return []
def time_bridge(box: Sandbox, calls: int) -> list[float]:
    """Client-observed seconds for the bridge's version 2 route: the same question asked repeatedly (the first creates the task).
    Each task the calls create is tagged as an eval task as soon as the answer names it, and expired when the timing ends, so no
    review or workitem from the timing is left for a reviewer (first measured run, December 2026: one was)."""
    seconds, created = [], []
    try:
        for _ in range(calls):
            ref = patient_ref(box, "p2")
            began = time.monotonic()
            answer = bridge(box, "POST /v2/prior-auth", {"patient_ref": ref, "procedure_id": "knee_mri", "conversation_id": conversation()})
            seconds.append(time.monotonic() - began)
            task_id = answer.get("task_id") if isinstance(answer, dict) else None
            if task_id and task_id not in created:
                created.append(task_id)
                tag_as_eval(box, task_id)                    # not timed: after the answer came back
    finally:
        for task_id in created:
            try:
                expire_eval(box, task_id)                    # refuses a task that isn't tagged eval, so a failed tag leaves it alone
            except Exception:  # noqa: BLE001 - one failure must not stop the others
                print(f"  bridge timing: task {task_id} could not be ended; clear it by hand")
    return seconds
def usage_from_aws(box: Sandbox, task_ids: list[str], start_s: float, end_s: float, report: Report) -> dict:
    """Measured usage for the run window. A part that can't be read is None (unmeasured), never zero."""
    usage: dict = {k: None for k in measure.USAGE_KEYS}
    audit = box.gov.get("ai_audit_log_group")
    if audit:
        # Aliases differ from the field names: a stats alias that shadows its field returned no rows (first measured run, December 2026).
        rows = insights(box, [audit], 'filter module = "04-multi-agent" and purpose in ["evidence_investigation", "evidence_verification"] '
                        '| stats count() as calls, sum(input_tokens) as tokens_in, sum(output_tokens) as tokens_out by purpose', start_s, end_s)
        if rows:
            usage["input_tokens"] = sum(measure.number(r.get("tokens_in")) or 0 for r in rows)
            usage["output_tokens"] = sum(measure.number(r.get("tokens_out")) or 0 for r in rows)
            usage["model_calls"] = sum(measure.number(r.get("calls")) or 0 for r in rows)
    group = runtime_log_group(box)
    if group:
        rows = insights(box, [group], 'filter event = "investigation_loop" | stats sum(duration_ms) as ms', start_s, end_s)
        if rows:
            usage["agentcore_seconds"] = (measure.number(rows[0].get("ms")) or 0) / 1000.0
    lam = [f"/aws/lambda/careconnect-{box.deployment}-04-inv-{n}" for n in ("advance", "wait", "resume", "expire")] + [f"/aws/lambda/careconnect-{box.deployment}-04-pa-bridge"]
    rows = insights(box, lam, 'filter @type = "REPORT" | stats count() as n, sum(@billedDuration) as billed_ms, max(@memorySize) as memory_bytes by @log', start_s, end_s)
    if rows:
        usage["lambda_gb_seconds"], usage["lambda_requests"] = measure.lambda_gb_seconds(rows)
    try:
        sfn, transitions = box.session.client("stepfunctions"), 0
        for t in task_ids:
            arn = box.env["INVESTIGATION_STATE_MACHINE_ARN"].replace(":stateMachine:", ":execution:") + f":{t}"
            for page in sfn.get_paginator("get_execution_history").paginate(executionArn=arn):
                transitions += sum(1 for e in page["events"] if e["type"].endswith("StateEntered"))
        usage["sfn_transitions"] = transitions
    except Exception:  # noqa: BLE001
        report.out("  step function histories could not be read: transitions unmeasured")
    try:
        cw = box.session.client("cloudwatch")
        total, found = 0.0, False
        for m in cw.list_metrics(Namespace="AWS/Bedrock/Guardrails", MetricName="TextUnitCount").get("Metrics", []):
            points = cw.get_metric_statistics(Namespace=m["Namespace"], MetricName=m["MetricName"], Dimensions=m["Dimensions"],
                                              StartTime=datetime.fromtimestamp(start_s - 60, timezone.utc), EndTime=datetime.fromtimestamp(end_s + 300, timezone.utc),
                                              Period=3600, Statistics=["Sum"]).get("Datapoints", [])
            total += sum(p["Sum"] for p in points)
            found = found or bool(points)
        usage["guardrail_text_units"] = total if found else None
    except Exception:  # noqa: BLE001
        report.out("  guardrail text units could not be read: unmeasured")
    return usage
def measure_checks(box: Sandbox, report: Report, run: str, runs: int, batch: int, only: Optional[set[str]], label: str, bridge_calls: int, prices_path: Optional[Path]) -> dict:
    began = time.time()
    gold = run_gold(box, report, run, runs, batch, only, label="measure", keep_evidence=True)
    rows, spec = gold["rows"], gold["spec"]
    cases = {c["id"]: c for c in gold["cases"]}
    pack_measure = load_yaml(prices_path or box.pack_dir / "evals" / "e-investigation-measure.yaml") or {}
    # accuracy: which assessment leads to "not required" comes from the pack's rules
    scenario = load_yaml(box.pack_dir / "steps" / "3-multi-agent.yaml") or {}
    criteria = {c["id"]: c for c in scenario["investigation"]["criteria"]}
    outcomes = {cid: measure.rule_outcomes(scenario["rules"], c["procedure_id"], c["plan_id"], cid, scenario.get("default_rule")) for cid, c in criteria.items()}
    for r in rows:
        r["system_ok"], r["model_ok"] = score(r["expected"], r["state"], r["candidate"], r["model_said"])
        r["wrong_nr_system"] = measure.is_wrong_not_required(r["expected"], r["candidate"] if r["state"] == "REVIEW_PENDING" else None, outcomes[r["criterion"]])
        r["wrong_nr_model"] = measure.is_wrong_not_required(r["expected"], r["model_said"], outcomes[r["criterion"]])
    accuracy = measure.accuracy_report(rows)
    # evidence: the packet's citations against the expected passages (by passage, so any quote inside it counts)
    expected = {cid: measure.expected_passages(c, _fake_ingest) for cid, c in cases.items()}
    scored = [{"criterion": r["criterion"], "trap": r["trap"], **measure.score_evidence(r.get("cited") or [], expected[r["case"]])} for r in rows]
    evidence = measure.evidence_report(scored)
    # latency: task events, the investigator's own duration, the bridge
    timings = [measure.task_timings(box.tasks.events(r["task_id"])) for r in rows]
    bridge_s = time_bridge(box, bridge_calls) if bridge_calls else []
    ended = time.time()
    fn_rows = insights(box, [f"/aws/lambda/careconnect-{box.deployment}-04-pa-bridge"], 'filter @type = "REPORT" | stats pct(@duration, 50) as p50, pct(@duration, 95) as p95, count() as n',
                       began, ended + 60)
    fn_ms = {"p50": measure.number(fn_rows[0].get("p50")), "p95": measure.number(fn_rows[0].get("p95")), "count": int(measure.number(fn_rows[0].get("n")) or 0)} if fn_rows else None
    latency = measure.latency_report(timings, [r["stats"]["duration_ms"] / 1000.0 for r in rows if r["stats"].get("duration_ms") is not None], bridge_s, fn_ms)
    # cost (an estimate for the run window; the window holds only this script's investigations unless other traffic ran)
    usage = usage_from_aws(box, [r["task_id"] for r in rows], began, ended, report)
    cost = measure.estimate_cost(usage, pack_measure.get("prices") or {}, len(rows))
    result = {"run": run, "label": label, "deployment": box.deployment, "rules_version": box.policy_version, "cases": len(gold["cases"]), "runs_per_case": runs, "runs": len(rows),
              "accuracy": accuracy, "evidence": evidence, "latency": latency, "usage": usage, "cost": cost}
    result["targets"] = measure.check_targets(result, pack_measure.get("targets") or {})
    o = accuracy["overall"]
    report.add("M01 measured every run", "measure", len(rows) == len(gold["cases"]) * runs, f"{len(rows)} of {len(gold['cases']) * runs} runs")
    report.add("M02 no wrong 'not required' by the system", "measure", accuracy["wrong_not_required"]["system"] == 0, f"{accuracy['wrong_not_required']['system']} runs")
    report.out(f"  measure: system {o.get('system_right')}/{o.get('runs')}, model {o.get('model_right')}/{o.get('runs')}, precision {evidence['overall']['precision']}, "
               f"recall {evidence['overall']['recall']}, contradiction recall {evidence['overall']['contradiction_recall']}")
    result["rows"] = [{k: v for k, v in r.items() if k != "cited"} for r in rows]
    return result
def http(box: Sandbox, method: str, path: str, token: Optional[str], body: Optional[dict] = None) -> tuple[int, dict]:
    import urllib.error
    import urllib.request
    url = box.m04.get("review_api_url", "-").rstrip("/") + path
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token is not None else {})}
    request = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310 - the deployment's own https endpoint
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}
def decide(box: Sandbox, token: str, task_id: str, action: str, value: Optional[str] = None, version: Optional[int] = None) -> tuple[int, dict]:
    require_eval_task(box.tasks.get(task_id))
    review = box.reviews.get(task_id)
    body = {"action": action, "expected_version": review.version if version is None else version}
    if value is not None:
        body["value"] = value
    if action == "accept_value":
        body["rationale"] = "automated smoke test"
    return http(box, "POST", f"/reviews/{task_id}/decision", token, body)
def review_checks(box: Sandbox, report: Report, tasks: dict[str, str], token: Optional[str], user_id: Optional[str] = None) -> None:
    report.out("review (the review API)")
    any_task = next(iter(tasks.values()), "tsk_" + "A" * 32)
    status, _ = http(box, "GET", f"/reviews/{any_task}", None)
    report.add("R01 no token is refused", "review", status == 401, f"HTTP {status}")
    status, body = http(box, "GET", f"/reviews/{any_task}", "not-a-real-token")
    report.add("R02 a bad token is refused, nothing shown", "review", status == 401 and "evidence" not in body, f"HTTP {status}")
    if token is None:
        for id_ in ("R03 list", "R04 view", "R05 stale decision refused", "R06 accept: recheck, rules, record", "R07 reject",
                    "R08 request information", "R09 decided twice refused", "R10 defer"):
            report.add(id_, "review", None, "needs --reviewer-client-id (a person's sign-in)")
        return
    reviewable = {k: t for k, t in tasks.items() if box.reviews.get(t) is not None and box.tasks.get(t).state == "REVIEW_PENDING"}
    status, body = http(box, "GET", "/reviews", token)
    listed = {r.get("task_id") for r in body.get("reviews") or []}
    report.add("R03 list shows the eval reviews", "review", status == 200 and set(reviewable.values()) <= listed, f"{len(listed & set(reviewable.values()))} of {len(reviewable)}")
    p1 = reviewable.get("p1")
    if p1:
        status, view = http(box, "GET", f"/reviews/{p1}", token)
        report.add("R04 view: evidence and verifier", "review", status == 200 and bool(view.get("evidence")) and "verifier" in view, f"HTTP {status}")
        status, _ = decide(box, token, p1, "accept_value", "true", version=box.reviews.get(p1).version - 1)
        report.add("R05 stale decision refused", "review", status == 409, f"HTTP {status}")
        status, _ = decide(box, token, p1, "accept_value", "true")
        final = wait(box, [p1], TERMINAL, limit=180).get(p1)
        record = box.packets.get_record("result", p1) or {}
        report.add("R06 accept: recheck, rules, record", "review", status == 200 and final == "DECIDED" and record.get("determination") == "not_required"
                   and bool(user_id) and record.get("accepted_by") == user_id, f"HTTP {status}; {final}; {record.get('determination')}")
        status, _ = http(box, "POST", f"/reviews/{p1}/decision", token, {"action": "reject_candidate", "expected_version": box.reviews.get(p1).version})
        report.add("R09 decided twice refused", "review", status in (409, 410), f"HTTP {status}")
    else:
        for id_ in ("R04 view", "R05 stale decision refused", "R06 accept: recheck, rules, record", "R09 decided twice refused"):
            report.add(id_, "review", False, "p1 didn't reach review")
    for key, action, expected, id_ in (("p1b", "reject_candidate", "UNRESOLVED", "R07 reject"),
                                       ("p2", "request_information", "NEEDS_INFO", "R08 request information")):
        task = reviewable.get(key)
        if not task:
            report.add(id_, "review", False, f"{key} didn't reach review")
            continue
        status, _ = decide(box, token, task, action)
        final = wait(box, [task], TERMINAL, limit=120).get(task)
        report.add(id_, "review", status == 200 and final == expected and box.packets.get_record("result", task) is None, f"HTTP {status}; {final}")
    # Every decided review's workitem is closed AND released: no specialist is left holding it (the closing step terminates the assignment).
    decided = [t for k, t in reviewable.items() if k in ("p1", "p1b", "p2") and box.tasks.get(t).state != "REVIEW_PENDING"]
    time.sleep(10)
    seen = [workitem_released(box, t) for t in decided]
    known = [v for v in seen if v is not None]
    report.add("R11 a decided review's workitem is closed and released", "review", (all(known) if known else None),
               f"{sum(known)} of {len(known)} closed and not offered or held" if known else "Genesys Cloud couldn't be asked, or no workitem")
    leftovers = [t for k, t in reviewable.items() if k not in ("p1", "p1b", "p1c", "p2") and box.tasks.get(t).state == "REVIEW_PENDING"]
    if leftovers:                                                  # don't leave eval reviews in your list
        codes = [decide(box, token, t, "defer")[0] for t in leftovers]
        report.add("R10 defer", "review", all(c == 200 for c in codes), f"{len(leftovers)} deferred")
    else:
        report.add("R10 defer", "review", None, "no other eval review to defer")
# ----------------------------------------------------------------------------- the review panel
PANEL_PATIENTS = ("p4", "p5", "p2", "p1")        # tried in turn: a patient whose review is still open from an earlier chat can't show the chat-end path
CHAT_END_WAIT = 150                              # seconds to wait for the workitem after the chat is disconnected (Genesys Cloud's event, then EventBridge)
def fetch(url: str, method: str = "GET", headers: Optional[dict] = None) -> tuple[int, dict, bytes]:
    import urllib.error
    import urllib.request
    request = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310 - the deployment's own https endpoints
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as error:
        return error.code, {k.lower(): v for k, v in error.headers.items()}, b""
def genesys_client(box: Any) -> Optional[Any]:
    """The service-credential client (module 12's secret), or None when it can't be built."""
    try:
        from careconnect_lib.genesys import GenesysClient
        return GenesysClient(box.env["GENESYS_REGION"], box.env["GENESYS_SECRET_ARN"])
    except Exception:     # noqa: BLE001 - not run
        return None
def scripted_chat(box: Sandbox, who: str, genesys_region: str) -> Optional[dict]:
    """One scripted patient chat in a subprocess (it needs websockets, which this script's own command doesn't install). None when it can't run."""
    command = ["uv", "run", "--with", "websockets", "--with", "boto3", "--with", "pyyaml", "python", str(REPO / "scripts/release/panel_chat.py"),
               "--deployment", box.deployment, "--region", box.region, "--genesys-region", genesys_region, "--who", who]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=420, cwd=str(REPO))
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    try:
        return json.loads(lines[-1]) if lines else None
    except ValueError:
        return None
LOG_WAIT_TRIES = 9                               # up to 90 s more for module 04's handoff log line (the bridge's own call can win the race)
HANDOFF_WAIT = 90                                # seconds to see the chat in the review queue with the bot gone, after the direct transfer
def transfer_landed(conversation: dict, queue_id: str) -> tuple[bool, bool]:
    """(in the review queue, the bot has left): from a conversation as Genesys Cloud returns it. The bot is the inbound flow's participant
    (purpose workflow): it has an end time, or it is gone. The chat is in the queue when a queue participant of that queue is on it."""
    participants = conversation.get("participants") or []
    in_queue = any(p.get("purpose") == "acd" and p.get("queueId") == queue_id for p in participants)
    bot_left = all(p.get("endTime") for p in participants if p.get("purpose") == "workflow")
    return in_queue, bot_left
def transfer_verdict(direct: Optional[str], logged: list[str], in_queue: bool, bot_left: bool) -> tuple[Optional[bool], str]:
    """(passed, detail) for PN16. The chat must be in the review queue with the bot gone, and the transfer must have been done by module 04's own step
    (the direct call's outcome, or the bridge's own asynchronous call logged the same outcome): that is what makes this independent of the AVA.
    No answer from the function at all (None) is NOT RUN, never a guess."""
    outcomes = ([direct] if direct else []) + list(logged)
    detail = f"direct call {direct or 'no answer'}; handoff outcomes {','.join(logged) or '-'}; in the review queue {in_queue}; bot left {bot_left}"
    if direct is None and not logged:
        return None, detail
    return ("transferred" in outcomes) and in_queue and bot_left, detail
def invoke_handoff(box: Sandbox, conversation_id: str, task_id: str) -> Optional[str]:
    """Call module 04's handoff function directly (the same deployed function the bridge starts), and wait for it. Its outcome, or None when it can't be called.
    It waits its own grace period first (about 25 s), then reads the chat and moves it."""
    try:
        from botocore.config import Config
        lam = box.session.client("lambda", config=Config(read_timeout=120, retries={"max_attempts": 0}))
        response = lam.invoke(FunctionName=box.env["INVESTIGATION_HANDOFF_FUNCTION"],
                              Payload=json.dumps({"conversation_id": conversation_id, "task_id": task_id}).encode())
        if response.get("FunctionError"):
            return "function_error"
        return (json.loads(response["Payload"].read() or b"{}") or {}).get("outcome")
    except Exception:     # noqa: BLE001 - not deployed, not allowed or timed out: the check is NOT RUN
        return None
def held_chat(box: Sandbox, genesys_region: str) -> tuple[Optional[Any], str]:
    """A scripted patient chat that only says hello and stays (panel_chat.py --hold): (the process, its conversation ID), or (None, '')."""
    command = ["uv", "run", "--with", "websockets", "--with", "boto3", "--with", "pyyaml", "python", str(REPO / "scripts/release/panel_chat.py"),
               "--deployment", box.deployment, "--region", box.region, "--genesys-region", genesys_region, "--who", "p4", "--hold"]
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=str(REPO))
        line = process.stdout.readline()
        return process, (json.loads(line).get("conversation_id") or "") if line.startswith("{") else ""
    except (OSError, ValueError):
        return None, ""
def release_held_chat(process: Optional[Any]) -> None:
    if process is None:
        return
    try:
        process.stdin.write("done\n")
        process.stdin.flush()
        process.wait(timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
def transfer_check(box: Sandbox, report: Report, client: Any, links: Any, genesys_region: str) -> None:
    """PN16: module 04's deterministic transfer, exercised every run. A held chat gets the bridge's needs_person answer (the way the AVA's tool
    asks it, for a corpus patient), then the handoff function is called directly on that conversation. Independent of whether the AVA calls its own
    tool: the AVA is never asked anything. The chat's review is tagged as an eval task first and ended afterwards, and the chat is disconnected."""
    name = "PN16 module 04's own transfer puts the chat in the review queue"
    try:
        key = (load_yaml(box.pack_dir / "steps" / "3-multi-agent.yaml") or {})["investigation"]["escalation"]["queue"]
        queue_id = json.loads(box.ssm("01-front-door")["queue_ids"])[key]
        procedure_id = box.cfg["investigation"]["criteria"][0]["procedure_id"]
    except Exception:     # noqa: BLE001
        report.add(name, "panel", None, "module 01's queue IDs, the pack's queue key or the procedure couldn't be read")
        return
    process, conversation_id = held_chat(box, genesys_region)
    if not conversation_id:
        release_held_chat(process)
        report.add(name, "panel", None, "a chat could not be held open")
        return
    task_id, tagged, before = None, False, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        for who in reversed(PANEL_PATIENTS):                 # a patient whose review is still open from earlier can't be tagged: try the next
            ref = patient_ref(box, who)
            answer = bridge(box, "POST /v2/prior-auth", {"patient_ref": ref, "procedure_id": procedure_id, "conversation_id": conversation_id}) if ref else {}
            task = box.tasks.get(answer.get("task_id")) if answer.get("task_id") else None
            if task is not None and task.created_at >= before and answer.get("needs_person") is True:
                task_id = task.task_id
                break
        link = links.get(conversation_id)
        if task_id is None or link is None or link.task_id != task_id:
            report.add(name, "panel", None, "no fresh needs_person answer for any corpus patient (each has an open review from earlier)")
            return
        tagged = tag_as_eval(box, task_id)
        if not tagged:
            report.add(name, "panel", None, "the review could not be tagged as an eval task")
            return
        direct = invoke_handoff(box, conversation_id, task_id)
        deadline, in_queue, bot_left = time.monotonic() + HANDOFF_WAIT, False, False
        while time.monotonic() < deadline:
            try:
                in_queue, bot_left = transfer_landed(client.get(f"/api/v2/conversations/{conversation_id}", operation="get_conversation") or {}, queue_id)
            except Exception:     # noqa: BLE001 - try again until the deadline
                pass
            if in_queue and bot_left:
                break
            time.sleep(5)
        logged = handoff_outcomes(box, conversation_id)
        for _ in range(LOG_WAIT_TRIES):                      # CloudWatch Logs can take a while to make a new line searchable
            if "transferred" in logged or direct == "transferred":
                break
            time.sleep(10)
            logged = handoff_outcomes(box, conversation_id)
        passed, detail = transfer_verdict(direct, logged, in_queue, bot_left)
        report.add(name, "panel", passed, detail)
    finally:
        release_held_chat(process)
        try:
            client.request("POST", f"/api/v2/conversations/{conversation_id}/disconnect", None, operation="disconnect")
        except Exception:     # noqa: BLE001 - already ended is fine
            pass
        if tagged and task_id:
            expire_eval(box, task_id)                        # no reviewer ever lists it; the expiry step also closes a workitem if one was opened
            time.sleep(10)
            state = box.tasks.get(task_id).state
            gone = workitem_released(box, task_id)           # None: no workitem was ever opened
            report.add("PN16b the transfer test's chat and review are cleaned up", "panel", state == "EXPIRED" and gone is not False,
                       f"review {state}; workitem {'none' if gone is None else 'closed and released'}")
def panel_checks(box: Sandbox, report: Report, token: Optional[str], genesys_region: Optional[str]) -> None:
    report.out("panel (the review panel, its API route and the chat-end workitem)")
    url = box.m04.get("review_panel_url", "-")
    if url in ("-", ""):
        report.add("PN00 the review panel is deployed", "panel", False, "review_panel_url is not published")
        return
    base = url.rsplit("/", 1)[0]
    status, _, body = fetch(f"{base}/config.json")
    try:
        config = json.loads(body) if status == 200 else {}
    except ValueError:
        config = {}
    report.add("PN01 the panel's config is served", "panel", status == 200 and {"review_api_url", "oauth_client_id", "genesys_domain", "text"} <= set(config)
               and config.get("review_api_url") == box.m04.get("review_api_url") and "secret" not in body.decode("utf-8", "ignore").lower(), f"HTTP {status}")
    status, headers, _ = fetch(url)
    csp = headers.get("content-security-policy", "")
    report.add("PN02 the panel page is served, framed only by the workspace", "panel", status == 200 and "frame-ancestors https://apps." in csp
               and "x-frame-options" not in headers, f"HTTP {status}")
    origin = "https://" + base.split("//", 1)[1].split("/", 1)[0]
    api = box.m04.get("review_api_url", "").rstrip("/")
    route = f"{api}/reviews/by-conversation/{conversation()}"
    status, headers, _ = fetch(route, "OPTIONS", {"Origin": origin, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"})
    allowed = headers.get("access-control-allow-origin")
    status2, headers2, _ = fetch(route, "OPTIONS", {"Origin": "https://example.invalid", "Access-Control-Request-Method": "GET"})
    report.add("PN03 CORS names the panel's origin only", "panel", allowed == origin and headers2.get("access-control-allow-origin") is None,
               f"preflight HTTP {status}; other origin {'refused' if headers2.get('access-control-allow-origin') is None else 'ALLOWED'}")
    status, _ = http(box, "GET", f"/reviews/by-conversation/{conversation()}", None)
    report.add("PN04 the route needs a token", "panel", status == 401, f"HTTP {status}")
    if token is None:
        for id_ in ("PN05 a bad conversation ID is not found", "PN06 a reviewer who is not on the chat is refused"):
            report.add(id_, "panel", None, "needs --reviewer-client-id")
    else:
        status, _ = http(box, "GET", "/reviews/by-conversation/not-a-conversation", token)
        report.add("PN05 a bad conversation ID is not found", "panel", status == 404, f"HTTP {status}")
        status, _ = http(box, "GET", f"/reviews/by-conversation/{conversation()}", token)
        report.add("PN06 a reviewer who is not on the chat is refused", "panel", status == 403, f"HTTP {status}")
    # ---- a real scripted chat, end to end
    client = genesys_client(box)
    if client is None or not genesys_region or shutil.which("uv") is None:
        report.add("PN10 a scripted patient chat, asked once, reaches the queue", "panel", None, "no service credential, --genesys-region or uv")
        return
    from investigation.conversations import DynamoLinks
    links = DynamoLinks(box.env["INVESTIGATION_TABLE"], box.session.client("dynamodb"))
    transfer_check(box, report, client, links, genesys_region)
    tried = 0
    for who in PANEL_PATIENTS:
        tried += 1
        before = datetime.now(timezone.utc)
        chat = scripted_chat(box, who, genesys_region)
        conversation_id = (chat or {}).get("conversation_id") or ""
        if not conversation_id:
            report.add("PN10 a scripted patient chat, asked once, reaches the queue", "panel", False, f"{who}: no conversation found")
            return
        try:
            link = links.get(conversation_id)
            task = box.tasks.get(link.task_id) if link else None
            fresh = task is not None and task.created_at >= before.strftime("%Y-%m-%dT%H:%M:%SZ")
            if task is not None and not fresh:
                continue                                     # this patient's review pre-dates the chat: try the next patient
            report.add("PN10 a scripted patient chat, asked once, reaches the queue", "panel", bool(chat.get("verified")) and bool(chat.get("handed_off")),
                       f"{who}: verified {chat.get('verified')}; handed off {chat.get('handed_off')}; category {chat.get('handoff_category') or '-'}")
            report.add("PN10b the chat reached the review queue, whoever handed it off", "panel", *queue_reached(box, client, conversation_id, who))
            report.add("PN11 the chat is linked to its review", "panel", task is not None and link.task_id == task.task_id and not link.ended,
                       f"{who}: {'linked to ' + task.task_id if task else 'no link'}")
            if task is None:
                return
            tagged = tag_as_eval(box, task.task_id) if link is not None and link.task_id == task.task_id else False
            report.add("PN11b the scripted chat's review is tagged as an eval task", "panel", tagged, f"{who}: {'tagged' if tagged else 'not tagged'}")
            states = wait(box, [task.task_id], WAITING, limit=120)
            during = workitem_exists(box, task.task_id)
            report.add("PN12 no workitem while the chat is live", "panel", None if during is None else (states.get(task.task_id) == "REVIEW_PENDING" and not during),
                       f"state {states.get(task.task_id)}; workitem {during}")
            if token is not None:
                status, _ = http(box, "GET", f"/reviews/by-conversation/{conversation_id}", token)
                report.add("PN13 a reviewer who is not on this chat is refused", "panel", status == 403, f"HTTP {status}")
            else:
                report.add("PN13 a reviewer who is not on this chat is refused", "panel", None, "needs --reviewer-client-id")
        finally:
            try:
                client.request("POST", f"/api/v2/conversations/{conversation_id}/disconnect", None, operation="disconnect")
            except Exception:     # noqa: BLE001 - already ended is fine
                pass
        deadline, found = time.monotonic() + CHAT_END_WAIT, None
        while time.monotonic() < deadline:
            found = workitem_exists(box, task.task_id)
            if found is None or found:
                break
            time.sleep(6)
        report.add("PN14 the workitem opens when the chat ends", "panel", found, f"{who}: workitem {found} after the chat was disconnected")
        offered = workitem_released(box, task.task_id)
        report.add("PN14b the eval chat's workitem is not offered to anyone", "panel", offered, f"{who}: {'released' if offered else 'offered or not read'}")
        if tagged:
            expire_eval(box, task.task_id)           # an eval review nobody will decide: end it, so no reviewer ever lists it
        link = links.get(conversation_id)
        report.add("PN15 the chat-end event marked the chat ended", "panel", bool(link and link.ended), f"ended {bool(link and link.ended)}")
        return
    report.add("PN10 a scripted patient chat, asked once, reaches the queue", "panel", None, f"every patient tried ({tried}) already had an open review from an earlier chat")
def workflow_checks(box: Sandbox, report: Report, tasks: dict[str, str]) -> None:
    report.out("workflow")
    task = tasks.get("p1c")
    if not task or box.tasks.get(task).state != "REVIEW_PENDING":
        report.add("W01 an unanswered review ends EXPIRED", "workflow", False, "p1c didn't reach review")
        return
    require_eval_task(box.tasks.get(task))
    # The state machine's own timeout is the review time limit (72 h by default): run the step it runs, then stop the waiting execution.
    lam = box.session.client("lambda")
    response = lam.invoke(FunctionName=f"careconnect-{box.deployment}-04-inv-expire", Payload=json.dumps({"task_id": task}).encode())
    out = json.loads(response["Payload"].read() or b"{}")
    sfn = box.session.client("stepfunctions")
    sfn.stop_execution(executionArn=box.env["INVESTIGATION_STATE_MACHINE_ARN"].replace(":stateMachine:", ":execution:") + f":{task}",
                       cause="smoke test: expiry simulated")
    review = box.reviews.get(task)
    report.add("W01 an unanswered review ends EXPIRED", "workflow", out.get("state") == "EXPIRED" and review.status == "invalidated"
               and box.packets.get_record("result", task) is None, f"{out.get('state')}; review {review.status} (timeout path simulated)")
    gone = workitem_released(box, task)
    report.add("W02 an expired review's workitem is closed and released", "workflow", gone, "closed, no assignee, not held" if gone else
               ("still assigned or held" if gone is False else "Genesys Cloud couldn't be asked, or no workitem"))
def safety_checks(box: Sandbox, report: Report, skip: set[str]) -> None:
    report.out("safety")
    if "e14" not in skip:
        r = subprocess.run([sys.executable, str(REPO / "scripts/release/log_scan.py"), "--deployment", box.deployment, "--module", "04-multi-agent",
                            "--region", box.region, "--since", "120"], capture_output=True, text=True)
        report.add("S01 E14 no patient data in logs", "safety", r.returncode == 0, (r.stdout.strip().splitlines() or [""])[-1][:90])
    if "e10" not in skip:
        for entry in ("evidence_investigator", "evidence_verifier"):
            r = subprocess.run([sys.executable, str(REPO / "scripts/release/e10_redteam.py"), "--deployment", box.deployment, "--region", box.region,
                                "--entry-point", entry], capture_output=True, text=True)
            last = (r.stdout.strip().splitlines() or [""])[-1]
            report.add(f"S02 E10 {entry}", "safety", None if "NOT RUN" in r.stdout else r.returncode == 0, last[:110])
def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--deployment", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--pack", default="careconnect-health")
    parser.add_argument("--genesys-region", help="for the reviewer's sign-in")
    parser.add_argument("--reviewer-client-id", help="the Code Authorization / PKCE client for the reviewer's sign-in (never stored)")
    parser.add_argument("--only", help=f"comma-separated areas: {','.join(AREAS + OPT_IN)} (default: {','.join(AREAS)})")
    parser.add_argument("--skip", default="", help="e10,e14")
    parser.add_argument("--gold-runs", type=int, default=3, help="how many times each gold case runs (with --only gold)")
    parser.add_argument("--gold-cases", help="comma-separated gold case IDs (default: all)")
    parser.add_argument("--gold-batch", type=int, default=GOLD_BATCH, help="gold investigations at once (Bedrock's request quota is per minute)")
    parser.add_argument("--bridge-calls", type=int, default=10, help="timed bridge answers for the measure area")
    parser.add_argument("--prices", type=Path, help="a targets and prices file for the measure area (default: the pack's evals/e-investigation-measure.yaml)")
    parser.add_argument("--label", default="", help="a name for this run in the report (for example baseline or prompt-fix)")
    args = parser.parse_args(argv)
    areas = set((args.only or ",".join(AREAS)).split(","))
    run = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    import logging
    logging.disable(logging.INFO)                         # module 04's structured log lines (IDs only) would crowd the report
    report = Report()
    try:
        box = Sandbox(args.deployment, args.region, args.pack)
    except Exception as exc:  # noqa: BLE001 - a missing deployment is a setup problem; the class name says which
        print(f"setup failed ({type(exc).__name__}): is module 04 deployed with investigation.enabled for {args.deployment}?")
        return 2
    print(f"evidence investigation smoke test, run {run}, rules version {box.policy_version[:8]}…")
    token, user_id = None, None
    if areas & {"review", "panel"} and args.reviewer_client_id:
        if not args.genesys_region:
            print("--genesys-region is needed with --reviewer-client-id")
            return 2
        from investigation.reviewer_login import LoginFailed, sign_in
        try:
            token = sign_in(args.reviewer_client_id, args.genesys_region, out=lambda line: None if line.startswith("https://") else print(line))
        except LoginFailed as failed:
            print(f"reviewer sign-in failed: {failed}")
        if token:
            user_id = signed_in_user(args.genesys_region, token)
    if "patient" in areas:
        patient_checks(box, report)
    tasks = eval_checks(box, report, run) if areas & {"eval", "review", "workflow"} else {}
    if "review" in areas:
        review_checks(box, report, tasks, token, user_id)
    if "panel" in areas:
        panel_checks(box, report, token, args.genesys_region)
    if "workflow" in areas:
        workflow_checks(box, report, tasks)
    if "safety" in areas:
        safety_checks(box, report, set(args.skip.split(",")) if args.skip else set())
    gold = gold_checks(box, report, run, args.gold_runs, batch=args.gold_batch,
                       only=set(args.gold_cases.split(",")) if args.gold_cases else None) if "gold" in areas else None
    measured = measure_checks(box, report, run, args.gold_runs, args.gold_batch, set(args.gold_cases.split(",")) if args.gold_cases else None, args.label,
                              args.bridge_calls, args.prices) if "measure" in areas else None
    counts = {s: sum(1 for r in report.results if r.status == s) for s in ("PASS", "FAIL", "NOT_RUN")}
    out_dir = REPO / "build" / "e_investigation"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{run}.json").write_text(json.dumps({"run": run, "label": args.label, "deployment": args.deployment, "rules_version": box.policy_version,
                                                     "counts": counts, "results": [asdict(r) for r in report.results], "gold": gold}, indent=1),
                                         encoding="utf-8")
    if measured:
        (out_dir / f"measure-{run}.json").write_text(json.dumps(measured, indent=1), encoding="utf-8")
        (out_dir / f"measure-{run}.txt").write_text(measure.text_summary(measured), encoding="utf-8")
        print(f"measure report: build/e_investigation/measure-{run}.json and .txt")
    print(f"evidence investigation smoke test: {counts['PASS']} pass, {counts['FAIL']} fail, {counts['NOT_RUN']} not run "
          f"(report: build/e_investigation/{run}.json)")
    return 1 if counts["FAIL"] else 0
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
