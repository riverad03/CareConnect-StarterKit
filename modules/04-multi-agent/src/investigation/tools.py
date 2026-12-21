"""The investigator's tools: five calls, a fixed scope, nothing else.
This is the boundary between a model and the documents. The rules, all enforced here:
- Scope is fixed by the server (ScopeContext), never by the model. No tool takes a patient,
  subject, tenant or criterion argument, and a call that includes any argument a tool
  doesn't declare is refused.
- The model only ever holds per-task aliases. An alias resolves to a document only inside this
  task's subject, so a made-up or borrowed alias finds nothing, and so does a document whose
  source type the scenario doesn't allow. Which of those it was is never revealed.
- Scope and limits are checked again on every call, including cursors and aliases the model
  was handed earlier. Nothing the model sends is trusted because it came back unchanged.
- A refusal is a ToolDenied with a short code, never an echo of what was sent. The loop stops
  on a denial.
- There is no tool that writes a fact, evaluates policy, or follows a web address.
  submit_evidence_packet checks the packet's shape and keeps it for the provenance step. It
  accepts nothing as true.
- Tool results containing document text are untrusted data, and the loop passes them to the
  model as such.
LocalToolSet runs in process. An AgentCore Gateway (MCP) target would expose these same five
tools with these same schemas; it is a plan only (investigation.live_connectors_enabled).
"""
from __future__ import annotations
from datetime import date, datetime, timezone
import copy
import hashlib
import re
from dataclasses import dataclass
from typing import Callable, Any, Optional
from careconnect_lib.contracts import InvalidInput, validate
from .documents import DocumentStore
from .index import InvalidCursor, PassageIndex
from .ingest import DocumentManifest
from .schemas import schema
READ_TOOLS = ("search_patient_documents", "read_document_passages", "get_document_metadata", "get_related_documents")
ALL_TOOLS = READ_TOOLS + ("submit_evidence_packet",)
DESCRIPTIONS = {
    "search_patient_documents": "Search this patient's documents by words. Returns matching passages with a short snippet.",
    "read_document_passages": "Read up to three named passages of one document, with a little text before and after.",
    "get_document_metadata": "Say what kind of document this is, its date, and whether a later version exists.",
    "get_related_documents": "List the documents this one points to, such as a referral naming a specialist's note.",
    "submit_evidence_packet": "Hand back what you found, with exact locators, then stop. A person will check it. Use assessment unknown if nothing supports an answer. "
                              "For supports_false, the statement that the patient does not have it goes in support. "
                              "Set stop_reason to packet_submitted, or no_results when no search matched; the system makes it fit the assessment.",
}
class ToolDenied(Exception):
    """A call was refused. `code` is a short fixed word, safe to log; the message never repeats the call.
    `detail`, for a malformed packet only, says which fields broke which rule ("packet.support[0].quote: additionalProperties"),
    never a value. It goes to the trace and back to the model so it can fix the packet."""
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail
_PATH = re.compile(r"^[A-Za-z0-9_.\[\]()]{1,80}$")
_RULES = {"type", "enum", "minLength", "maxLength", "pattern", "required", "additionalProperties", "minItems", "maxItems"}
_SIZE_RULES = {"minLength", "maxLength", "minItems", "maxItems"}
def _schema_limit(root: Optional[dict], path: str, rule: str) -> Optional[int]:
    """The schema's own number for a size rule at a field path such as 'packet.gaps[0]', or None. The number comes from our
    schema, never from the packet, so it is safe to log and to hand back."""
    node = root
    for part in path.split("."):
        name, _, rest = part.partition("[")
        node = (node or {}).get("properties", {}).get(name) if name else node
        for _ in range(rest.count("]")):
            node = (node or {}).get("items")
    value = (node or {}).get(rule)
    return value if isinstance(value, int) else None
def safe_detail(message: str, limit: int = 5, root: Optional[dict] = None) -> str:
    """'<path>: <rule>' problems from the contracts helper, kept only if the path is a plain field path and the rule a known one.
    A field name the model made up could hold any text, so an odd one becomes "(an undeclared field)" before it is logged.
    With the schema (root), a size rule also carries the schema's limit ('packet.gaps[0]: maxLength 200'): told only
    "maxLength", the model wrote the same long gap again until it ran out of turns (sandbox gold run, December 2026)."""
    kept = []
    for problem in message.split("; ")[:limit]:
        path, _, rule = problem.rpartition(": ")
        if rule not in _RULES:
            continue
        if not _PATH.match(path):
            path = "(an undeclared field)"
        number = _schema_limit(root, path, rule) if rule in _SIZE_RULES else None
        kept.append(f"{path}: {rule}" + (f" {number}" if number is not None else ""))
    return "; ".join(kept) or "the packet doesn't match the evidence_packet schema"
@dataclass(frozen=True)
class ScopeContext:
    """What this task may touch. Built by the server from the verified request; the model never sees or sets it."""
    tenant: str
    subject_key: str
    task_id: str
    procedure_id: str
    criterion_id: str
    policy_version: str
    source_types: tuple[str, ...]      # the kinds of document the scenario allows for this criterion
@dataclass(frozen=True)
class Limits:
    search_results: int = 5
    snippet_chars: int = 160
    passages_per_read: int = 3
    passage_chars: int = 2000
    context_chars: int = 200
def alias_for(task_id: str, doc_id: str) -> str:
    """A stable per-task name for a document. Different tasks name the same document differently."""
    return "doc_" + hashlib.sha256(f"{task_id}|{doc_id}".encode()).hexdigest()[:10]
def readable_documents(scope: ScopeContext, documents: DocumentStore) -> dict[str, str]:
    """alias -> doc_id for the documents this task may read: this subject's, of a source type the scenario allows.
    The one definition of 'readable', used by the tools and by the provenance check, so they can't disagree."""
    found: dict[str, str] = {}
    for doc_id in sorted({d for d, _ in documents.documents(scope.subject_key)}):
        versions = documents.versions(scope.subject_key, doc_id)
        manifest = documents.manifest(scope.subject_key, doc_id, versions[-1]) if versions else None
        if manifest and manifest.subject_key == scope.subject_key and manifest.source_type in scope.source_types:
            found[alias_for(scope.task_id, doc_id)] = doc_id
    return found
def tool_specs() -> list[dict]:
    """The tools in the shape a Converse toolConfig wants: name, description, JSON Schema for the input."""
    specs = []
    for name in ALL_TOOLS:
        if name == "submit_evidence_packet":
            input_schema = {"type": "object", "additionalProperties": False, "required": ["packet"],
                            "properties": {"packet": copy.deepcopy(schema("evidence_packet"))}}
        else:
            input_schema = copy.deepcopy(schema(f"{name}.input"))
        specs.append({"name": name, "description": DESCRIPTIONS[name], "input_schema": input_schema})
    return specs
class LocalToolSet:
    def __init__(self, scope: ScopeContext, documents: DocumentStore, index: PassageIndex, limits: Limits = Limits(),
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc), screen: Optional[Callable[[str], str]] = None):
        """screen: the guardrail's verdict on one text (GovernedModel.screen). With it, a blocked snippet or passage is withheld and
        the rest is returned; without it (tests, or no guardrail), nothing is screened here and the whole-result check still applies."""
        self.scope, self.documents, self.index, self.limits, self.now, self.screen = scope, documents, index, limits, now, screen
        self.submitted: Optional[dict] = None
        self.trace: list[dict] = []        # what was done, by name and ID, never by text
        self._task_tag = hashlib.sha256(scope.task_id.encode()).hexdigest()[:8]
    def reopen_submit(self) -> None:
        """Let the model submit again after the loop's rule check refused its packet (it is handed back, up to the loop's limit)."""
        self.submitted = None
    # ------------------------------------------------------------------ the one entry point
    def execute(self, name: str, arguments: Any) -> dict:
        """Run one tool call. Returns the validated result, or raises ToolDenied."""
        try:
            return self._execute(name, arguments)
        except ToolDenied as denied:
            entry = {"tool": name if name in ALL_TOOLS else "unknown", "outcome": "denied", "code": denied.code}
            if denied.detail:
                entry["detail"] = denied.detail
            self.trace.append(entry)
            raise
    def _execute(self, name: str, arguments: Any) -> dict:
        if name not in ALL_TOOLS:
            raise ToolDenied("unknown_tool")
        if self.submitted is not None:
            raise ToolDenied("already_submitted")
        if not isinstance(arguments, dict):
            raise ToolDenied("invalid_arguments")
        if name == "submit_evidence_packet":
            return self._submit(arguments)
        try:
            validate(schema(f"{name}.input"), arguments)       # undeclared arguments (a subject, a URL...) fail here
        except InvalidInput:
            raise ToolDenied("invalid_arguments") from None
        result = getattr(self, f"_{name}")(arguments)
        validate(schema(f"{name}.output"), result)              # only declared fields reach the model
        return result
    # ------------------------------------------------------------------ scope, checked on every call
    def _documents(self) -> dict[str, str]:
        """alias -> doc_id for the documents this task may read: this subject's, of an allowed source type."""
        return readable_documents(self.scope, self.documents)
    def _resolve(self, alias: str, version: Optional[int] = None) -> tuple[str, int, DocumentManifest, str]:
        """(doc_id, version, manifest, text) for an alias of this task, or ToolDenied. One answer for 'no such' and 'not yours'."""
        doc_id = self._documents().get(alias)
        if doc_id is None:
            raise ToolDenied("not_available")
        versions = self.documents.versions(self.scope.subject_key, doc_id)
        use = versions[-1] if version is None else version
        if use not in versions:
            raise ToolDenied("not_available")
        manifest = self.documents.manifest(self.scope.subject_key, doc_id, use)
        text = self.documents.text(self.scope.subject_key, doc_id, use)
        if manifest is None or text is None or manifest.subject_key != self.scope.subject_key \
                or manifest.source_type not in self.scope.source_types:
            raise ToolDenied("not_available")
        return doc_id, use, manifest, text
    def _blocked(self, text: str) -> bool:
        """True when the guardrail blocks this text. A check that fails can't vouch for the text, so the call is refused."""
        if self.screen is None or not text:
            return False
        try:
            return self.screen(text) == "blocked"
        except Exception:     # noqa: BLE001 - the class name is enough; nothing from the error is kept
            raise ToolDenied("screen_failed") from None
    def _age(self, day: str) -> int:
        """Days since a document's date, worked out now, on every call: nothing is stored or kept up to date.
        The model gets an age, not a calendar date. The scenario's guardrail masks every YYYY-MM-DD date as a possible date of birth,
        so a date reached the model as a placeholder and it went looking for one (sandbox, December 2026). Provenance still checks
        freshness against the real stored date."""
        return max(0, (self.now().date() - date.fromisoformat(day)).days)
    # ------------------------------------------------------------------ the tools
    def _search_patient_documents(self, args: dict) -> dict:
        requested = args.get("source_types")
        if requested and not set(requested) <= set(self.scope.source_types):
            raise ToolDenied("source_type_not_allowed")
        allowed = list(requested or self.scope.source_types)
        cursor = args.get("cursor")
        inner = None
        if cursor:
            tag, _, inner = cursor.partition(".")
            if tag != self._task_tag or not inner:
                raise ToolDenied("invalid_cursor")             # a cursor from another task, or made up
        try:
            hits, more = self.index.search(self.scope.subject_key, args["query"], source_types=allowed,
                                           limit=self.limits.search_results, cursor=inner)
        except InvalidCursor:
            raise ToolDenied("invalid_cursor") from None
        except ValueError:
            raise ToolDenied("invalid_arguments") from None
        by_doc = {doc_id: alias for alias, doc_id in self._documents().items()}
        results, withheld = [], []
        for hit in hits:
            alias = by_doc.get(hit.doc_id)
            text = self.documents.text(self.scope.subject_key, hit.doc_id, hit.version)
            if alias is None or text is None:
                continue                                        # not readable by this task: never shown
            snippet = text[hit.start:hit.end][: self.limits.snippet_chars]
            if self._blocked(snippet):                         # one hostile passage is withheld, not the whole search
                withheld.append(f"{alias}:{hit.version}:{hit.passage_id}")
                continue
            results.append({"document_alias": alias, "version": hit.version, "passage_id": hit.passage_id,
                            "source_type": hit.source_type, "age_days": self._age(hit.date), "snippet": snippet})
        self.trace.append({"tool": "search_patient_documents", "outcome": "ok", "results": len(results),
                           "passages": [f"{r['document_alias']}:{r['version']}:{r['passage_id']}" for r in results],
                           "query_chars": len(args["query"]), "query_sha": hashlib.sha256(args["query"].encode()).hexdigest()[:12]})
        if withheld:
            self.trace[-1]["withheld"] = withheld
        out: dict = {"results": results, **({"withheld": len(withheld)} if withheld else {})}
        if more:
            out["next_cursor"] = f"{self._task_tag}.{more}"
        return out
    def _read_document_passages(self, args: dict) -> dict:
        _, version, manifest, text = self._resolve(args["document_alias"], args["version"])
        ids = list(dict.fromkeys(args["passage_ids"]))
        passages, withheld = [], []
        for passage_id in ids[: self.limits.passages_per_read]:
            index = next((i for i, p in enumerate(manifest.passages) if p.id == passage_id), None)
            if index is None:
                raise ToolDenied("not_available")
            p = manifest.passages[index]
            before = text[manifest.passages[index - 1].start:manifest.passages[index - 1].end] if index > 0 else ""
            after = text[manifest.passages[index + 1].start:manifest.passages[index + 1].end] if index + 1 < len(manifest.passages) else ""
            entry = {"passage_id": p.id, "start": p.start, "end": p.end, "text": text[p.start:p.end][: self.limits.passage_chars],
                     "context_before": before[-self.limits.context_chars:], "context_after": after[: self.limits.context_chars]}
            if self._blocked("\n".join((entry["context_before"], entry["text"], entry["context_after"]))):
                # Something in the passage or its neighbors is blocked. Gold run, December 2026: a real finding next to a hostile paragraph
                # was withheld with it, so the investigator never saw the evidence. Screen the pieces one at a time: the passage is
                # withheld only if it is blocked itself; a blocked neighbor is dropped from the context and never shown.
                if self._blocked(entry["text"]):
                    withheld.append(f"{args['document_alias']}:{version}:{p.id}")   # never read, so it can never be cited
                    continue
                for side in ("context_before", "context_after"):
                    if self._blocked(entry[side]):
                        entry[side] = ""
            passages.append(entry)
        trace = {"tool": "read_document_passages", "outcome": "ok",
                 "passages": [f"{args['document_alias']}:{version}:{p['passage_id']}" for p in passages]}
        if withheld:
            trace["withheld"] = withheld
        self.trace.append(trace)
        return {"document_alias": args["document_alias"], "version": version, "source_type": manifest.source_type,
                "age_days": self._age(manifest.date), "passages": passages, **({"withheld": len(withheld)} if withheld else {})}
    def _get_document_metadata(self, args: dict) -> dict:
        doc_id, version, manifest, _ = self._resolve(args["document_alias"], args["version"])
        latest = self.documents.versions(self.scope.subject_key, doc_id)[-1]
        self.trace.append({"tool": "get_document_metadata", "outcome": "ok", "documents": [f"{args['document_alias']}:{version}"]})
        return {"document_alias": args["document_alias"], "version": version, "source_type": manifest.source_type, "age_days": self._age(manifest.date),
                "length": manifest.length, "passage_count": len(manifest.passages), "latest_version": latest, "superseded": latest > version}
    def _get_related_documents(self, args: dict) -> dict:
        doc_id, _, manifest, _ = self._resolve(args["document_alias"])
        readable = self._documents()
        by_doc = {d: a for a, d in readable.items()}
        related = []
        for reference in manifest.references:
            alias = by_doc.get(reference)                       # a reference to something unreadable, or absent, is dropped
            if alias is None:
                continue
            latest = self.documents.versions(self.scope.subject_key, reference)[-1]
            latest_manifest = self.documents.manifest(self.scope.subject_key, reference, latest)
            related.append({"document_alias": alias, "source_type": latest_manifest.source_type, "age_days": self._age(latest_manifest.date),
                            "latest_version": latest})
        self.trace.append({"tool": "get_related_documents", "outcome": "ok", "documents": [r["document_alias"] for r in related]})
        return {"related": related}
    def _submit(self, arguments: dict) -> dict:
        """Check the packet's shape and keep it. Writes nothing and accepts nothing as true."""
        wrapper = {"type": "object", "additionalProperties": False, "required": ["packet"],
                   "properties": {"packet": schema("evidence_packet")}}
        try:
            validate(wrapper, arguments)
        except InvalidInput as problem:
            raise ToolDenied("invalid_packet", safe_detail(str(problem), root=wrapper)) from None
        if arguments["packet"]["criterion_id"] != self.scope.criterion_id:
            raise ToolDenied("invalid_packet", "packet.criterion_id: not this task's criterion")   # a packet about something else
        self.submitted = copy.deepcopy(arguments["packet"])
        self.trace.append({"tool": "submit_evidence_packet", "outcome": "ok", "assessment": self.submitted["assessment"],
                           "support": len(self.submitted["support"]), "contradictions": len(self.submitted["contradictions"])})
        return {"accepted_for_review": True}
