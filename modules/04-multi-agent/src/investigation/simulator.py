"""A console stand-in for the nurse's review panel, over the real review API.
The panel (module 09) and Genesys queue assignment aren't built. Until they are, this shows how a reviewer meets the API:
it calls the same ReviewApi, with the same checks, and nothing else. It is for trying the flow offline and for tests.
    list                       what is assigned to me
    view <number | task id>    one review, with the passages in context
    accept true|false <why>    accept a value, with a reason
    reject [why]               reject the proposed reading: this is NOT a negative fact
    info <what is needed>      ask for more information
    defer [why]                leave it unresolved
    quit
Rules it keeps: a decision applies to the review version I last viewed (so a review that changed since is refused, not
overwritten); what a model wrote is labeled with the AI label and never shown as a finding; a verifier that couldn't check
says so, and is never shown as a pass; a refusal prints the code and nothing else. Protected text is printed here, to the
reviewer, and goes nowhere else: no log, no file.
"""
from __future__ import annotations
from typing import Callable, Optional
from .review_api import ReviewApi, ReviewDenied
HELP = """commands:
  list                      what is assigned to you
  view <number | task id>   one review, with the passages in context
  accept true|false <why>   accept a value, with a reason
  reject [why]              reject the proposed reading (this is NOT a negative fact)
  info <what is needed>     ask for more information
  defer [why]               leave it unresolved
  quit"""
def render_view(view: dict) -> str:
    """One review as plain text. The proposed value is shown as a proposal, and AI-written text carries its label."""
    label = view["ai_label"]
    lines = [f"task {view['task_ref']}   criterion {view['criterion_id']}   rules version {view['policy_version']}   review version {view['review_version']}",
             f"proposed reading: {view['candidate']}  (a proposal for you to check, not a fact)"]
    if not view["evidence"]:
        lines.append("no documents were searched: the structured records disagree and a person has to reconcile them.")
    for item in view["evidence"]:
        text, quote = item["passage_text"], item["quote"]
        at = text.find(quote)
        shown = text[:at] + "[[" + quote + "]]" + text[at + len(quote):] if at >= 0 else text
        lines += [f"[{item['id']}] {'SUPPORTS' if item['side'] == 'support' else 'CONTRADICTS'}  {item['document']} v{item['version']} {item['passage']}  "
                  f"({item['source_type']}, {item['date']}, characters {item['start']}-{item['end']})",
                  f"     {shown}", f"     {label} {item['interpretation']}"]
    for gap in view["gaps"]:
        lines.append(f"gap: {gap}")
    verifier = view["verifier"]
    if verifier["status"] == "unavailable":
        lines.append(f"verifier: NOT CHECKED ({verifier.get('reason', 'unavailable')}). This is not a pass.")
    else:
        flags = "; ".join(f"[{f['evidence']}] {f['status']}" + (f" ({', '.join(f['flags'])})" if f["flags"] else "") for f in verifier["findings"])
        lines.append(f"verifier ({label} second reading, not a decision): {verifier['status']}   {flags}")
    return "\n".join(lines)
class Simulator:
    def __init__(self, api: ReviewApi, token: str, out: Callable[[str], None] = print):
        self.api, self.token, self.out = api, token, out
        self._numbers: dict[int, str] = {}
        self._seen: dict[str, int] = {}          # task id -> the review version I last viewed
        self._current: Optional[str] = None
    def execute(self, line: str) -> bool:
        """Run one command. False means quit."""
        word, _, rest = line.strip().partition(" ")
        rest = rest.strip()
        try:
            if word in ("quit", "exit"):
                return False
            elif word == "list":
                self._list()
            elif word == "view":
                self._view(rest)
            elif word == "accept":
                value, _, why = rest.partition(" ")
                if value not in ("true", "false") or not why.strip():
                    self.out("usage: accept true|false <why>")
                else:
                    self._decide({"action": "accept_value", "value": value, "rationale": why.strip()})
            elif word == "reject":
                self._decide({"action": "reject_candidate", **({"rationale": rest} if rest else {})})
            elif word == "info":
                self._decide({"action": "request_information", **({"rationale": rest} if rest else {})})
            elif word == "defer":
                self._decide({"action": "defer", **({"rationale": rest} if rest else {})})
            else:
                self.out(HELP if word in ("help", "") else "unknown command. Type help.")
        except ReviewDenied as denied:
            self.out(f"refused: {denied.code}")
        return True
    def loop(self, read: Callable[[str], str] = input) -> None:
        self.out(HELP)
        while self.execute(read("review> ")):
            pass
    def _list(self) -> None:
        items = self.api.list_assigned(self.token)
        self._numbers = {n: item["task_id"] for n, item in enumerate(items, start=1)}
        if not items:
            self.out("nothing is assigned to you.")
        for n, item in enumerate(items, start=1):
            self.out(f"{n}. {item['task_ref']}  {item['criterion_id']}  proposed: {item['candidate']}  verifier: {item['verifier_status']}")
    def _view(self, which: str) -> None:
        task_id = self._numbers.get(int(which)) if which.isdigit() else which
        view = self.api.view(self.token, task_id)
        self._current, self._seen[task_id] = task_id, view["review_version"]
        self.out(render_view(view))
    def _decide(self, decision: dict) -> None:
        if self._current is None or self._current not in self._seen:
            self.out("view a review first: a decision applies to the version you looked at.")
            return
        result = self.api.decide(self.token, self._current, {**decision, "expected_version": self._seen[self._current]})
        self.out(f"recorded (review version {result['review_version']}).")
        self._current = None
