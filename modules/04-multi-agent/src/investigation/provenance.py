"""The provenance check: does each citation point at real, readable, applicable evidence? No model is involved.
Before anything is shown to a verifier or a reviewer, every citation in the packet is resolved against the
original stored document, in this order:
    1. scope        the alias is one this task may read (this subject's, of an allowed source type)
    2. version      that version exists
    3. subject      the stored manifest belongs to this subject
    4. date         the document's date isn't in the future and isn't older than the criterion's window
    5. hash         the stored text still matches the hash ingest recorded (never a model-supplied hash)
    6. locator      [start, end) is a non-empty interval inside the named passage
The first failure decides a citation's outcome:
    quarantined  a scope failure (steps 1 and 3): the packet is sealed, no one on the review side can read it.
                 Someone cited something this task could not have read. That is not a mistake to correct.
    rejected     any other failure.
Any citation that fails makes the whole packet unusable. A model that cites one thing wrongly isn't trusted
on the rest, and evidence that fails a check is never forwarded as accepted. The quoted text for a valid
citation is cut from the stored document here, never taken from the model, and stays in protected storage.
"""
from __future__ import annotations
from dataclasses import dataclass, replace
from datetime import date, datetime
from .documents import DocumentStore
from .ingest import locator_ok, sha256_of
from .tools import ScopeContext, readable_documents
@dataclass(frozen=True)
class Citation:
    side: str                   # support | contradiction
    ref: str                    # alias:version:passage
    status: str                 # valid | rejected | quarantined
    code: str                   # a fixed word: ok, inaccessible, no_such_version, subject_mismatch, source_type, date_future, date_stale,
                                # hash_mismatch, bad_locator
@dataclass(frozen=True)
class Evidence:
    """A citation that passed, with what a verifier and a reviewer need. Protected: it holds the quoted text."""
    side: str
    doc_id: str
    version: int
    passage: str
    start: int
    end: int
    quote: str                  # cut from the stored text by offsets, never from the model
    passage_text: str           # the whole passage the quote sits in, so a verifier can see a "no" the quote cut off
    interpretation: str         # the model's words, kept apart from the quote
    date: str
    source_type: str
    sha256: str                 # the hash ingest recorded
@dataclass(frozen=True)
class Validation:
    kind: str                   # candidate | no_evidence | invalid | quarantined
    citations: tuple[Citation, ...]
    evidence: tuple[Evidence, ...]
    @property
    def quarantined(self) -> bool:
        return self.kind == "quarantined"
    @property
    def usable(self) -> bool:
        return self.kind == "candidate"
    def codes(self) -> list[dict]:
        """What may be logged or stored outside protected storage: statuses and codes, never text."""
        return [{"side": c.side, "ref": c.ref, "status": c.status, "code": c.code} for c in self.citations]
def _day(value: str) -> date:
    return date.fromisoformat(value)
def validate_packet(packet: dict, scope: ScopeContext, documents: DocumentStore, *, now: datetime, freshness_days: int) -> Validation:
    """Check every citation of a packet that already passed packet.check_packet."""
    entries = [("support", e) for e in packet["support"]] + [("contradiction", e) for e in packet["contradictions"]]
    if not entries:
        return Validation("no_evidence", (), ())
    readable = readable_documents(scope, documents)
    results: list[Citation] = []
    evidence: list[Evidence] = []
    for side, entry in entries:
        ref = f"{entry['doc']}:{entry['version']}:{entry['passage']}"
        outcome = _check(entry, readable, scope, documents, now, freshness_days)
        if isinstance(outcome, tuple):
            status, code = outcome
            results.append(Citation(side, ref, status, code))
        else:
            results.append(Citation(side, ref, "valid", "ok"))
            evidence.append(replace(outcome, side=side))
    if any(c.status == "quarantined" for c in results):
        return Validation("quarantined", tuple(results), ())            # nothing is passed on from a packet that failed scope
    if any(c.status != "valid" for c in results):
        return Validation("invalid", tuple(results), ())
    return Validation("candidate", tuple(results), tuple(evidence))
def _check(entry: dict, readable: dict, scope: ScopeContext, documents: DocumentStore, now: datetime, freshness_days: int):
    """('rejected'|'quarantined', code) or an Evidence."""
    doc_id = readable.get(entry["doc"])
    if doc_id is None:
        return ("quarantined", "inaccessible")
    if entry["version"] not in documents.versions(scope.subject_key, doc_id):
        return ("rejected", "no_such_version")
    manifest = documents.manifest(scope.subject_key, doc_id, entry["version"])
    text = documents.text(scope.subject_key, doc_id, entry["version"])
    if manifest is None or text is None:
        return ("rejected", "no_such_version")
    if manifest.subject_key != scope.subject_key:
        return ("quarantined", "subject_mismatch")
    if manifest.source_type not in scope.source_types:
        return ("rejected", "source_type")
    age = (now.date() - _day(manifest.date)).days
    if age < 0:
        return ("rejected", "date_future")
    if age > freshness_days:
        return ("rejected", "date_stale")
    if sha256_of(text) != manifest.sha256 or len(text) != manifest.length:
        return ("rejected", "hash_mismatch")
    if not locator_ok(manifest, entry["passage"], entry["start"], entry["end"]):
        return ("rejected", "bad_locator")
    passage = manifest.passage(entry["passage"])
    return Evidence("", doc_id, entry["version"], entry["passage"], entry["start"], entry["end"], text[entry["start"]:entry["end"]],
                    text[passage.start:passage.end], entry["interpretation"], manifest.date, manifest.source_type, manifest.sha256)
