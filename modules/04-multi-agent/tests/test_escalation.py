"""An unknown result goes to a person: the workitem, its queue, and what must never be in it.
Genesys Cloud and SSM are scripted. Nothing here has run against a real org. Fictional values. Self-contained (E2).
"""
from __future__ import annotations
import json
from dataclasses import replace
import pytest
from careconnect_lib.contracts import InvalidInput, validate
from investigation.escalation import Escalation, EscalationSettings, workitem_text
from investigation.schemas import schema
from investigation.workflow import Workflow
from stack import NURSE, NURSE_TOKEN, OTHER_TOKEN, Stack, script_confirmed, script_nothing
WORKBIN, WORKTYPE, QUEUE, CLOSED = ("1b1b1b1b-0000-4000-8000-000000000001", "2c2c2c2c-0000-4000-8000-000000000002",
                                    "3d3d3d3d-0000-4000-8000-000000000003", "4e4e4e4e-0000-4000-8000-000000000004")
PARAMETER = "/careconnect/demo/01-front-door/queue_ids"
SETTINGS = EscalationSettings(queue_key="specialists", queue_ids_parameter=PARAMETER, workbin_id=WORKBIN, worktype_id=WORKTYPE)
class FakeGenesys:
    """Scripted Task Management: a query by tag, a create, a worktype read and a patch."""
    def __init__(self, *, fail_on=None, statuses=None):
        self.items: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.fail_on = fail_on
        self.statuses = [{"id": "open-status", "category": "Open"}, {"id": CLOSED, "category": "Closed"}] if statuses is None else statuses
    def _fail(self, op):
        if self.fail_on == op:
            raise RuntimeError("scripted failure")
    def post(self, path, body, operation="post"):
        self.calls.append(("POST", path))
        self._fail(operation)
        if path.endswith("/terminate"):
            item = self.items[path.rsplit("/", 2)[1]]
            if item.get("statusId") != CLOSED:
                raise RuntimeError("terminated before closed: Genesys Cloud would refuse the closed status afterwards")
            item["assignmentState"] = "Terminated"
            item.pop("assignee", None)
            return item
        if path.endswith("/query"):
            tag = body["filters"][1]["values"][0]
            return {"entities": [{"id": w["id"]} for w in self.items.values() if w["externalTag"] == tag]}
        item = {**body, "id": f"workitem-{len(self.items) + 1}"}
        self.items[item["id"]] = item
        return item
    def get(self, path, operation="get"):
        self.calls.append(("GET", path))
        self._fail(operation)
        if "/workitems/" in path:
            item = self.items[path.rsplit("/", 1)[1]]
            category = "Closed" if item.get("statusId") == CLOSED else "Open"
            return {**item, "statusCategory": category}
        return {"statuses": self.statuses}
    def request(self, method, path, body=None, operation="request"):
        self.calls.append((method, path))
        self._fail(operation)
        item = self.items[path.rsplit("/", 1)[1]]
        if item.get("assignmentState") == "Terminated":
            raise RuntimeError("409: cannot update a terminated workitem")     # as Genesys Cloud does
        item["statusId"] = body["statusId"]
def parameter(value=None, error=None):
    def read(name):
        assert name == PARAMETER
        if error:
            raise error
        return json.dumps({"specialists": QUEUE} if value is None else value)
    return read
def task_of(stack, script=script_nothing):
    return stack.ask(script).task
# ------------------------------------------------------------------ the workitem
def test_the_workitem_is_created_in_the_queue_with_the_task_as_its_tag():
    s, g = Stack(), FakeGenesys()
    task = task_of(s)
    assert Escalation(SETTINGS, g, parameter()).open(task) == "created"
    (item,) = g.items.values()
    assert item["queueId"] == QUEUE and item["workbinId"] == WORKBIN and item["typeId"] == WORKTYPE and item["externalTag"] == task.task_id
    validate(schema("escalation_workitem"), {k: v for k, v in item.items() if k != "id"})
def test_the_words_are_fixed_text_and_three_ids_only():
    task = task_of(Stack())
    name, description = workitem_text(task)
    name, description = workitem_text(task, no_evidence=True)
    assert name == f"Evidence review: no document evidence {task.task_id}"
    rest = description.replace(task.task_id, "T").replace(task.criterion_id, "C").replace(task.procedure_id, "P")
    assert rest == "The evidence search found no answer. Task T, criterion C, procedure P. Open the review for the detail. Demo only."
    name, description = workitem_text(task)
    assert name == f"Evidence review {task.task_id}"
    rest = description.replace(task.task_id, "T").replace(task.criterion_id, "C").replace(task.procedure_id, "P")
    assert rest == "A review is waiting for a decision. Task T, criterion C, procedure P. Open the review for the detail. Demo only."
    assert task.subject_key not in name + description and "pr_" not in name + description
def test_a_second_open_for_the_same_task_creates_nothing():
    s, g = Stack(), FakeGenesys()
    task = task_of(s)
    escalation = Escalation(SETTINGS, g, parameter())
    assert [escalation.open(task), escalation.open(task)] == ["created", "exists"] and len(g.items) == 1
@pytest.mark.parametrize("reader", [parameter(error=RuntimeError("no such parameter")), parameter(value={"other": QUEUE}), parameter(value={"specialists": ""}),
                                    lambda name: "not json"])
def test_a_missing_parameter_or_key_creates_the_workitem_without_a_queue(reader):
    s, g = Stack(), FakeGenesys()
    assert Escalation(SETTINGS, g, reader).open(task_of(s)) == "created_without_queue"
    (item,) = g.items.values()
    assert "queueId" not in item
def test_an_eval_tasks_workitem_is_closed_and_released_at_once():
    s, g = Stack(), FakeGenesys()
    task = replace(task_of(s), tenant="eval-run1")
    assert Escalation(SETTINGS, g, parameter()).open(task) == "created_without_queue"
    (item,) = g.items.values()
    assert item["statusId"] == CLOSED and item["assignmentState"] == "Terminated"
def test_an_eval_tasks_workitem_has_no_queue_and_no_preferred_agent():
    s, g = Stack(), FakeGenesys()
    task = replace(task_of(s), tenant="eval-run1")
    settings = EscalationSettings("specialists", PARAMETER, WORKBIN, WORKTYPE, preferred_agent_id=NURSE)
    assert Escalation(settings, g, parameter()).open(task) == "created_without_queue"
    (item,) = g.items.values()
    assert "queueId" not in item and "preferredAgentIds" not in item and item["workbinId"] == WORKBIN and item["externalTag"] == task.task_id
    validate(schema("escalation_workitem"), {k: v for k, v in item.items() if k not in ("id", "statusId", "assignmentState")})
def test_a_pack_with_no_queue_key_creates_it_without_a_queue():
    s, g = Stack(), FakeGenesys()
    settings = EscalationSettings("", PARAMETER, WORKBIN, WORKTYPE)
    assert Escalation(settings, g, parameter()).open(task_of(s)) == "created_without_queue"
def test_without_a_workbin_and_worktype_nothing_is_called():
    s, g = Stack(), FakeGenesys()
    assert Escalation(EscalationSettings("k", PARAMETER, "", ""), g, parameter()).open(task_of(s)) == "not_configured" and g.calls == []
@pytest.mark.parametrize("operation", ["query_workitems", "create_workitem"])
def test_a_failure_is_an_outcome_never_an_exception_and_never_logs_text(operation, capsys):
    s, g = Stack(), FakeGenesys(fail_on=operation)
    assert Escalation(SETTINGS, g, parameter()).open(task_of(s)) == "failed"
    logged = capsys.readouterr().out
    assert "RuntimeError" in logged and "scripted failure" not in logged
# ------------------------------------------------------------------ closing
def test_closing_sets_the_closed_status_and_a_second_close_is_harmless():
    s, g = Stack(), FakeGenesys()
    task = task_of(s)
    escalation = Escalation(SETTINGS, g, parameter())
    escalation.open(task)
    assert escalation.close(task.task_id) == "closed" and next(iter(g.items.values()))["statusId"] == CLOSED
    assert escalation.close(task.task_id) == "closed"
def test_closing_with_no_workitem_does_nothing():
    assert Escalation(SETTINGS, FakeGenesys(), parameter()).close("tsk_" + "A" * 32) == "none"
def test_a_worktype_with_no_closed_status_is_reported_not_raised():
    s, g = Stack(), FakeGenesys(statuses=[{"id": "x", "category": "Open"}])
    task = task_of(s)
    escalation = Escalation(SETTINGS, g, parameter())
    escalation.open(task)
    assert escalation.close(task.task_id) == "no_closed_status"
@pytest.mark.parametrize("state", ["AcdStarted", "Alerting", "Connected", "Held", "Parked", "Disconnected"])
def test_closing_a_workitem_a_specialist_still_holds_ends_the_assignment_first(state):
    s, g = Stack(), FakeGenesys()
    task = task_of(s)
    escalation = Escalation(SETTINGS, g, parameter())
    escalation.open(task)
    item = next(iter(g.items.values()))
    item.update(assignmentState=state, assignee={"id": "someone"})
    assert escalation.close(task.task_id) == "closed"
    assert item["assignmentState"] == "Terminated" and "assignee" not in item and item["statusId"] == CLOSED
    methods = [m for m, p in g.calls if p.endswith("/terminate") or m == "PATCH"]
    assert methods == ["PATCH", "POST"]                                        # the closed status, then terminate
def test_an_already_closed_but_held_workitem_is_released_without_a_second_status_change():
    s, g = Stack(), FakeGenesys()
    task = task_of(s)
    escalation = Escalation(SETTINGS, g, parameter())
    escalation.open(task)
    item = next(iter(g.items.values()))
    item.update(statusId=CLOSED, assignmentState="Held", assignee={"id": "someone"})
    assert escalation.close(task.task_id) == "closed" and item["assignmentState"] == "Terminated"
    assert not [m for m, _ in g.calls if m == "PATCH"]
def test_an_idle_workitem_is_not_terminated():
    s, g = Stack(), FakeGenesys()
    task = task_of(s)
    escalation = Escalation(SETTINGS, g, parameter())
    escalation.open(task)
    escalation.close(task.task_id)
    assert not [p for _, p in g.calls if p.endswith("/terminate")]
def test_a_second_close_of_a_terminated_workitem_changes_nothing():
    s, g = Stack(), FakeGenesys()
    task = task_of(s)
    escalation = Escalation(SETTINGS, g, parameter())
    escalation.open(task)
    next(iter(g.items.values()))["assignmentState"] = "Held"
    assert escalation.close(task.task_id) == "closed"
    calls = len(g.calls)
    assert escalation.close(task.task_id) == "closed"
    assert not [m for m, p in g.calls[calls:] if m == "PATCH" or p.endswith("/terminate")]
@pytest.mark.parametrize("operation", ["query_workitems", "get_workitem", "terminate_workitem", "get_worktype", "close_workitem"])
def test_a_failure_to_close_is_an_outcome_not_an_exception(operation):
    s, g = Stack(), FakeGenesys()
    task = task_of(s)
    Escalation(SETTINGS, g, parameter()).open(task)
    next(iter(g.items.values()))["assignmentState"] = "Held"          # so the terminate call is made
    g.fail_on = operation
    assert Escalation(SETTINGS, g, parameter()).close(task.task_id) == "failed"
# ------------------------------------------------------------------ the contract
def test_the_contract_refuses_anything_beyond_the_fixed_fields():
    body = {"name": "Evidence review x", "typeId": WORKTYPE, "workbinId": WORKBIN, "externalTag": "tsk_" + "A" * 32, "description": "Fixed."}
    validate(schema("escalation_workitem"), body)
    for extra in ({"patientName": "Example"}, {"dateOfBirth": "2000-01-01"}, {"externalTag": "not-a-task"}):
        with pytest.raises(InvalidInput):
            validate(schema("escalation_workitem"), {**body, **extra})
# ------------------------------------------------------------------ the workflow around it
def workflow_for(s, escalation):
    return Workflow(pipeline=s.pipeline, tasks=s.tasks, reviews=s.reviews, waits=None, engine=s.engine, send_success=lambda t, o: None,
                    clock=lambda: s.now, wait_ttl_seconds=3600, escalation=escalation)
class Recorder:
    def __init__(self, fail=False):
        self.opened, self.closed, self.fail = [], [], fail
    def open(self, task, no_evidence=False):
        self.opened.append((task.task_id, no_evidence))
        if self.fail:
            raise RuntimeError("boom")
    def close(self, task_id):
        self.closed.append(task_id)
        if self.fail:
            raise RuntimeError("boom")
def test_every_review_opens_one_workitem_and_the_name_says_whether_there_is_evidence():
    s = Stack()
    rec = Recorder()
    flow = workflow_for(s, rec)
    unknown = s.ask(script_nothing).task
    flow.advance({"task_id": unknown.task_id})
    assert rec.opened == [(unknown.task_id, True)]
    ordinary = Stack()
    rec2 = Recorder()
    task = ordinary.ask(script_confirmed).task
    workflow_for(ordinary, rec2).advance({"task_id": task.task_id})
    assert rec2.opened == [(task.task_id, False)]
def test_a_review_with_evidence_gets_a_real_workitem_with_the_fixed_name_and_the_pack_queue():
    s, g = Stack(), FakeGenesys()
    task = s.ask(script_confirmed).task
    workflow_for(s, Escalation(SETTINGS, g, parameter())).advance({"task_id": task.task_id})
    (item,) = g.items.values()
    assert item["name"] == f"Evidence review {task.task_id}" and item["queueId"] == QUEUE and item["externalTag"] == task.task_id
    assert "preferredAgentIds" not in item and s.counters["specialist_calls"] == 0
def test_the_reviewer_user_id_is_only_the_preferred_agent():
    s, g = Stack(), FakeGenesys()
    task = s.ask(script_confirmed).task
    settings = EscalationSettings("specialists", PARAMETER, WORKBIN, WORKTYPE, preferred_agent_id=NURSE)
    assert Escalation(settings, g, parameter()).open(task) == "created"
    (item,) = g.items.values()
    assert item["preferredAgentIds"] == [NURSE] and item["queueId"] == QUEUE
    validate(schema("escalation_workitem"), {k: v for k, v in item.items() if k != "id"})
    # it limits nobody: a different holder of the role decides the review
    s.api.after_decision = lambda task_id: None
    assert s.accept(task.task_id, token=OTHER_TOKEN)["status"] == "recorded"
    assert s.reviews.get(task.task_id).decided_by != NURSE
def test_a_workitem_failure_never_blocks_the_review():
    s = Stack()
    task = s.ask(script_nothing).task
    flow = workflow_for(s, Recorder(fail=True))
    assert flow.advance({"task_id": task.task_id}) == {"task_id": task.task_id, "state": "REVIEW_PENDING"}
    assert s.api.view(NURSE_TOKEN, task.task_id)["notice"] == "no document evidence found"
    s.api.decide(NURSE_TOKEN, task.task_id, {"action": "reject_candidate", "expected_version": 1})
    assert flow.resume({"task_id": task.task_id})["state"] == "UNRESOLVED"
def test_the_workitem_is_closed_when_the_review_is_decided_or_expires():
    s = Stack()
    rec = Recorder()
    flow = workflow_for(s, rec)
    decided = s.ask(script_nothing).task
    s.api.after_decision = lambda task_id: None
    s.api.decide(NURSE_TOKEN, decided.task_id, {"action": "defer", "expected_version": 1})
    flow.resume({"task_id": decided.task_id})
    assert rec.closed == [decided.task_id]
    class NoWaits:
        def take(self, task_id):
            return None
    flow.waits = NoWaits()
    other = Stack()
    task = other.ask(script_confirmed).task
    rec3 = Recorder()
    flow3 = workflow_for(other, rec3)
    flow3.waits = NoWaits()
    flow3.expire({"task_id": task.task_id})
    assert rec3.closed == [task.task_id]                                            # a review with evidence has a workitem too
    third = Stack()
    unknown = third.ask(script_nothing).task
    rec4 = Recorder()
    flow4 = workflow_for(third, rec4)
    flow4.waits = NoWaits()
    assert flow4.expire({"task_id": unknown.task_id})["state"] == "EXPIRED" and rec4.closed == [unknown.task_id]
def test_the_workitem_stays_open_when_a_stale_decision_opens_a_new_review():
    s = Stack()
    rec = Recorder()
    flow = workflow_for(s, rec)
    task = s.ask(script_nothing).task
    s.api.after_decision = lambda task_id: None
    s.accept(task.task_id)
    s.roles.current[NURSE] = frozenset()                                          # the reviewer lost the role before the recheck
    assert flow.resume({"task_id": task.task_id})["state"] == "REVIEW_PENDING" and rec.closed == []

class PagedGenesys(FakeGenesys):
    """Genesys Cloud's filtered query can return empty pages with an `after` cursor before the match (sandbox, December 2026)."""
    def __init__(self, empty_pages, endless=False, **kw):
        super().__init__(**kw)
        self.empty_pages, self.endless, self.afters = empty_pages, endless, []
    def post(self, path, body, operation="post"):
        if path.endswith("/query"):
            self.afters.append(body.get("after"))
            if self.endless or len(self.afters) <= self.empty_pages:
                self.calls.append(("POST", path))
                return {"entities": [], "after": f"cursor-{len(self.afters)}"}
        return super().post(path, body, operation)
def test_the_workitem_is_found_past_empty_pages_by_following_the_cursor():
    genesys, item = PagedGenesys(empty_pages=0), task_of(Stack())
    escalation = Escalation(SETTINGS, genesys, parameter())
    escalation.open(item)
    genesys.empty_pages, genesys.afters = 3, []
    assert escalation.close(item.task_id) == "closed"
    assert genesys.afters == [None, "cursor-1", "cursor-2", "cursor-3"]
def test_a_query_that_never_ends_is_a_failure_never_a_missing_workitem():
    genesys, item = PagedGenesys(empty_pages=0, endless=True), task_of(Stack())
    escalation = Escalation(SETTINGS, genesys, parameter())
    assert escalation.close(item.task_id) == "failed"
    assert escalation.open(item) == "failed" and not [c for c in genesys.calls if c == ("POST", "/api/v2/taskmanagement/workitems")]
