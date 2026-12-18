"""A replay of one task from what was recorded, for an operator or an auditor.
It rebuilds the story from the append-only events and the tool trace: when each state change
happened and why, which documents and passages were looked at (by alias, version and passage
ID), and under which rules version. It never includes document text, a search query, a
quotation, an interpretation or a reviewer's wording: those stay in protected storage, and
this function never reads them. Nothing here changes any record.
"""
from __future__ import annotations
from typing import Optional
from .documents import PacketStore
from .reviews import ReviewStore
from .store import TaskStore
def replay(store: TaskStore, packets: PacketStore, task_id: str, reviews: Optional[ReviewStore] = None) -> Optional[dict]:
    task = store.get(task_id)
    if task is None:
        return None
    trace = packets.get_trace(task_id) or []
    sources, denials = [], 0
    for entry in trace:
        if entry.get("outcome") == "denied":
            denials += 1
        sources += entry.get("passages") or entry.get("documents") or []
    review = reviews.get(task_id) if reviews is not None else None
    result = packets.get_record("result", task_id)          # determination, reason, who accepted and the evidence references: no text
    checks = [{"check": e["tool"], "outcome": e["outcome"], **({"detail": e["citations"]} if "citations" in e else {}),
               **({"reason": e["reason"]} if "reason" in e else {})} for e in trace if e.get("tool") in ("provenance", "verifier")]
    return {
        "task_ref": task.task_id[:8] + "…" + task.task_id[-4:],                 # masked
        "criterion_id": task.criterion_id, "procedure_id": task.procedure_id, "plan_id": task.plan_id,
        "policy_version": task.policy_version, "state": task.state, "final": task.state == "DECIDED",
        "timeline": [{"seq": e["seq"], "at": e["at"], "from": e["from_state"], "to": e["to_state"], "reason": e["reason_code"]}
                     for e in store.events(task_id)],
        "tool_calls": [{"tool": t["tool"], "outcome": t["outcome"], **({"code": t["code"]} if "code" in t else {})} for t in trace
                       if t.get("tool") not in ("provenance", "verifier")],
        "sources_accessed": sorted(set(sources)),
        "denials": denials,
        "checks": checks,
        "reviewer": None if review is None else {"status": review.status, "review_version": review.version, "action": review.decision_action,
                                                  "value": review.decision_value, "by": review.decided_by, "at": review.decided_at,
                                                  "invalidated_for": review.invalid_reason},
        "result": None if result is None else {"determination": result["determination"], "reason_code": result["reason_code"],
                                               "accepted_value": result["accepted_value"], "accepted_by": result["accepted_by"],
                                               "review_version": result["review_version"], "policy_version": result["policy_version"],
                                               "evidence": result["evidence"]},
    }
def render(story: dict) -> str:
    """The replay as plain lines."""
    lines = [f"task {story['task_ref']}  criterion {story['criterion_id']}  rules version {story['policy_version']}",
             f"state {story['state']} ({'final' if story['final'] else 'not a final answer'})"]
    lines += [f"  {e['seq']:>2} {e['at']}  {e['from']} -> {e['to']}  ({e['reason']})" for e in story["timeline"]]
    lines.append(f"tool calls: {len(story['tool_calls'])}, denied: {story['denials']}")
    lines += [f"  saw {source}" for source in story["sources_accessed"]]
    lines += [f"check {c['check']}: {c['outcome']}" + (f" ({c['reason']})" if "reason" in c else "") for c in story["checks"]]
    reviewer = story["reviewer"]
    if reviewer:
        lines.append(f"review v{reviewer['review_version']}: {reviewer['status']}" + (f", {reviewer['action']} by {reviewer['by']}" if reviewer["action"] else "")
                     + (f", then invalidated: {reviewer['invalidated_for']}" if reviewer["invalidated_for"] else ""))
    if story["result"]:
        r = story["result"]
        lines.append(f"result: {r['determination']} ({r['reason_code']}), accepted {r['accepted_value']} by {r['accepted_by']} on review v{r['review_version']}")
    return "\n".join(lines)
