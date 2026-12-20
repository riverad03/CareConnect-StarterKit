"""A whole investigation stack for end-to-end tests (spec 04-evidence-investigation, phase 4).
Everything is the real code except the three things that need a network: the investigator model and the verifier model
(scripted Bedrock behind the real governed helper), the specialist's model (a fake), and Genesys Cloud (scripted roles).
So a scenario runs intake, the engine, the runtime, provenance, the verifier, the review store and API, the recheck and
the specialist for real, and the tests can say what each did and, as important, what none of them did.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from conftest import CONFIG
from fakes import Counters, FakeAuditLog, FakeBedrock, FakeParticipation, FakeRoleLookup, governed, text_reply, tool_reply
from agent import core
from agent.rules import Rules
from investigation import runtime_app
from investigation.conversations import MemoryLinks
from investigation.coordinator import Coordinator, Criterion
from investigation.documents import MemoryPacketStore
from investigation.engine import Engine, MemoryDeadLetters
from investigation.intake import intake
from investigation.pipeline import CurrentFacts, Pipeline, SpecialistUnavailable
from investigation.review_api import MemoryAudit, ReviewApi
from investigation.reviews import MemoryReviewStore
from investigation.runtime_app import Deps
from investigation.settings import Caps
from investigation.store import MemoryTaskStore
from investigation.tools import alias_for
from investigation.verifier import Verifier
from test_investigation_disabled import runtime as specialist_runtime
from test_tools import ALLOWED, TEXTS, A, B, world
NOW = datetime(2025, 12, 15, 9, 0, tzinfo=timezone.utc)
ROLE = "CareConnect PA Reviewer (demo)"
NURSE, OTHER_NURSE, AGENT = ("11111111-2222-4333-8444-555555555555", "99999999-2222-4333-8444-555555555555", "77777777-2222-4333-8444-555555555555")
# Made-up access tokens for the scripted role lookup. Not credentials: they only tell the test callers apart.
NURSE_TOKEN = "nurse-token-1"  # careconnect:allow-hardcoded: a made-up caller label for tests, not a credential  # pragma: allowlist secret
OTHER_TOKEN = "other-token-2"  # careconnect:allow-hardcoded: a made-up caller label for tests, not a credential  # pragma: allowlist secret
AGENT_TOKEN = "agent-token-3"  # careconnect:allow-hardcoded: a made-up caller label for tests, not a credential  # pragma: allowlist secret
TOKENS = {NURSE_TOKEN: (NURSE, {ROLE}), OTHER_TOKEN: (OTHER_NURSE, {ROLE}), AGENT_TOKEN: (AGENT, {"Agent"})}
SENTENCE = "Imaging confirms osteoarthritis of the right knee."
CORRECTION = "Imaging does not show osteoarthritis."
S1 = TEXTS["spec_v1"].index(SENTENCE)
S2 = TEXTS["spec_v2"].index(CORRECTION)
CRITERION = Criterion("fact_one", "scan", "plan_b", freshness_days=365, definition="A made-up definition.", source_types=tuple(ALLOWED))
def ehr_fact(status, as_of="2025-12-01"):
    return {"id": "fact_one", "status": status, "source": "none" if status == "unknown" else "structured", "as_of": None if status == "unknown" else as_of}
def verifier_says(candidate="supported", flags=()):
    return lambda request: text_reply(json.dumps({"candidate_status": candidate, "findings": [{"evidence": "e1", "status": candidate, "flags": list(flags)}]}))
def locator(doc, version, passage, start, end, task_id, interpretation="Proposed reading."):
    return {"doc": alias_for(task_id, doc), "version": version, "passage": passage, "start": start, "end": end, "interpretation": interpretation}
def packet(task_id, assessment, support=(), contradictions=(), gaps=(), stop=None):
    return {"criterion_id": "fact_one", "assessment": assessment, "support": list(support), "contradictions": list(contradictions), "gaps": list(gaps),
            "stop_reason": stop or ("conflict" if assessment == "conflicting" else "packet_submitted" if assessment.startswith("supports") else "no_results")}
def search(query="osteoarthritis"):
    return ("search_patient_documents", {"query": query})
def read(task_id, doc, version, passage="p2"):
    return ("read_document_passages", {"document_alias": alias_for(task_id, doc), "version": version, "passage_ids": [passage]})
def submit(p):
    return ("submit_evidence_packet", {"packet": p})
# ---- scripts: what the (scripted) investigator model does for a task
def script_confirmed(task_id):
    """The referral leads to the specialist's note, which confirms the criterion (T05)."""
    p = packet(task_id, "supports_true", support=[locator("spec_note", 1, "p2", S1, S1 + len(SENTENCE), task_id)])
    return [tool_reply(search()), tool_reply(("get_related_documents", {"document_alias": alias_for(task_id, "referral_one")})),
            tool_reply(read(task_id, "spec_note", 1)), tool_reply(submit(p))]
def script_correction(task_id):
    """A later correction contradicts the earlier note (T06)."""
    p = packet(task_id, "conflicting", support=[locator("spec_note", 1, "p2", S1, S1 + len(SENTENCE), task_id)],
               contradictions=[locator("spec_note", 2, "p2", S2, S2 + len(CORRECTION), task_id)], gaps=["Which note is current?"])
    return [tool_reply(search()), tool_reply(read(task_id, "spec_note", 1)), tool_reply(read(task_id, "spec_note", 2)), tool_reply(submit(p))]
def script_negative(task_id):
    p = packet(task_id, "supports_false", support=[locator("spec_note", 2, "p2", S2, S2 + len(CORRECTION), task_id)])
    return [tool_reply(search()), tool_reply(read(task_id, "spec_note", 2)), tool_reply(submit(p))]
def script_nothing(task_id):
    p = packet(task_id, "unknown", gaps=["No document mentions the criterion."])
    return [tool_reply(search("shoulder")), tool_reply(submit(p))]
def script_wrong_subject(task_id):
    """The model cites another patient's document it could not have read (T08)."""
    p = packet(task_id, "supports_true", support=[locator("b_note", 1, "p1", 0, 10, task_id)])
    return [tool_reply(search()), tool_reply(read(task_id, "spec_note", 1)), tool_reply(submit(p))]
def script_unread(task_id):
    p = packet(task_id, "supports_true", support=[locator("spec_note", 1, "p2", S1, S1 + len(SENTENCE), task_id)])
    return [tool_reply(search()), tool_reply(submit(p))]
class StaticFacts:
    """The structured record as it is now. A test changes `value` to simulate the record changing while a review waits."""
    def __init__(self, status="unknown", plan="plan_b", subject=A):
        self.value = CurrentFacts(subject, plan, [ehr_fact(status)])
        self.asked = 0
    def current(self, subject_key):
        self.asked += 1
        return self.value
class Stack:
    def __init__(self, *, verifier_enabled=True, verifier_reply=None, specialist=None):
        self.now = NOW
        self.counters = Counters()
        self.tasks, self.reviews, self.packets = MemoryTaskStore(), MemoryReviewStore(), MemoryPacketStore()
        self.documents, self.index = world()
        self.dead, self.audit = MemoryDeadLetters(), MemoryAudit()
        self.roles = FakeRoleLookup(TOKENS)
        self.engine = Engine(self.tasks, self.dead, max_attempts=3, lease_seconds=60)
        self.coordinator = Coordinator(Rules.from_config(CONFIG), [CRITERION])
        self.facts = StaticFacts()
        self.specialist_requests: list = []
        self.runtime_deps = Deps(store=self.tasks, documents=self.documents, index=self.index, packets=self.packets, model=None,
                                 criteria=[{"id": "fact_one", "procedure_id": "scan", "plan_id": "plan_b", "definition": CRITERION.definition,
                                            "source_types": list(ALLOWED)}], policy_version="v1.abc", caps=Caps(), clock=lambda: 0.0)
        self.verifier_fake = FakeBedrock([], policy=verifier_reply or verifier_says())
        self.verifier = Verifier(governed(self.verifier_fake, FakeAuditLog()), verifier_enabled)
        rt = specialist_runtime()
        def real_specialist(request):
            self.specialist_requests.append(json.loads(json.dumps(request)))
            self.counters.bump("specialist_calls")
            return core.handle(request, rt_factory=lambda: rt)
        self.pipeline = Pipeline(engine=self.engine, store=self.tasks, documents=self.documents, packets=self.packets, reviews=self.reviews,
                                 roles=self.roles, coordinator=self.coordinator, verifier=self.verifier, facts=self.facts,
                                 specialist=self._specialist(specialist or real_specialist), invoke_runtime=lambda task_id: runtime_app.investigate({"task_id": task_id}, self.runtime_deps),
                                 clock=lambda: self.now, policy_version="v1.abc", reviewer_role=ROLE, review_ttl_seconds=72 * 3600)
        self.links, self.participants = MemoryLinks(), FakeParticipation()
        self.api = ReviewApi(reviews=self.reviews, tasks=self.tasks, packets=self.packets, roles=self.roles, reviewer_role=ROLE, ai_label="AI-generated:",
                             clock=lambda: self.now, audit=self.audit, after_decision=self.pipeline.resume,
                             links=self.links, participation=self.participants, reasons=CONFIG["reasons"], messages=PENDING_WORDS)
    def _specialist(self, fn):
        self.specialist = fn
        return fn
    def ask(self, script=script_confirmed, status="unknown", subject=A, advance=True):
        """A patient's question reaches the coordinator; if it needs investigating, the automatic steps run to the review."""
        result = intake(self.coordinator, self.engine, tenant="demo", subject_key=subject, procedure_id="scan", plan_id="plan_b",
                        statuses=[{"criterion_id": "fact_one", "status": status, "source": "none" if status == "unknown" else "structured",
                                   "as_of": None if status == "unknown" else "2025-12-01"}],
                        policy_version="v1.abc", now=self.now, ttl_seconds=7 * 86400)
        if result.kind != "task":
            return result
        if not advance:
            return result
        fake = FakeBedrock(script(result.task.task_id) if script else [])
        self.investigator = fake
        self.runtime_deps.model = governed(fake, FakeAuditLog())
        self.pipeline.advance(result.task.task_id)
        return result
    def task(self, task_id):
        return self.tasks.get(task_id)
    def accept(self, task_id, value="true", token=NURSE_TOKEN, version=None, rationale="The specialist's note confirms it."):
        version = version if version is not None else self.reviews.get(task_id).version
        return self.api.decide(token, task_id, {"action": "accept_value", "value": value, "rationale": rationale, "expected_version": version})

# ------------------------------------------------------------------ the version 2 bridge context, over this stack
PENDING_WORDS = {"pending_review": "We need to review additional documentation before we can confirm whether prior authorization is required.",
                 "needs_info": "We need more documentation before we can confirm whether prior authorization is required.",
                 "unresolved": "We can't confirm right now whether prior authorization is required.",
                 "hold_for_specialist": "Documents need review. Please hold while I connect you with a specialist."}
PATIENT_REF = "pr_" + "A" * 32  # pragma: allowlist secret (a made-up patient reference)
CONVERSATION = "123e4567-e89b-12d3-a456-426614174000"
class Bridge:
    """The version 2 bridge context wired to a Stack, with counters for everything the bridge could do."""
    def __init__(self, stack, *, status="unknown", plan="plan_b", subject=A, script=script_confirmed, record_result=True, legacy=None, workflow=True):
        from investigation.bridge_v2 import Context
        self.stack, self.status, self.plan, self.subject, self.script, self.record_result = stack, status, plan, subject, script, record_result
        self.counters, self.records, self.started = Counters(), [], []
        def coverage(ref):
            self.counters.bump("coverage")
            if self.plan is None:
                return {"status": "not_found", "reason_code": "session_not_found"}
            facts = self.status if isinstance(self.status, list) else [ehr_fact(self.status)]
            return {"status": "ok", "plan_id": self.plan, "subject_key": self.subject, "facts": facts}
        def record(ref, procedure_id, determination):
            self.records.append((ref, procedure_id, determination))
            if isinstance(self.record_result, Exception):
                raise self.record_result
            return self.record_result
        def legacy_check(request):
            self.counters.bump("legacy")
            return legacy(request) if legacy else {"status": "ok", "determination": "required", "explanation": "AI-generated: Needs approval first.", "case_offer": True}
        def on_admitted(task):
            self.started.append(task.task_id)
            if workflow:
                fake = FakeBedrock(self.script(task.task_id) if self.script else [])
                stack.investigator = fake
                stack.runtime_deps.model = governed(fake, FakeAuditLog())
                stack.pipeline.advance(task.task_id)
        self.ctx = Context(tenant="demo", procedure_ids=["scan", "therapy"], case_offer_for=["required", "more_information_needed"],
                           coordinator=stack.coordinator, engine=stack.engine, store=stack.tasks, packets=stack.packets, reasons=CONFIG["reasons"],
                           messages=PENDING_WORDS, policy_version="v1.abc", ttl_seconds=7 * 86400, coverage=coverage, legacy=legacy_check,
                           specialist=stack.specialist, record=record, on_admitted=on_admitted, clock=lambda: stack.now, reviews=stack.reviews,
                           links=stack.links)
    def check(self, procedure="scan", patient_ref=PATIENT_REF):
        from investigation.bridge_v2 import check_v2
        return check_v2({"patient_ref": patient_ref, "procedure_id": procedure, "conversation_id": CONVERSATION}, self.ctx)
    def result(self, task_id, patient_ref=PATIENT_REF):
        from investigation.bridge_v2 import result_v2
        return result_v2({"patient_ref": patient_ref, "task_id": task_id, "conversation_id": CONVERSATION}, self.ctx)
