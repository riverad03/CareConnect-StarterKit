"""Ingest: the one place a document's canonical text, hash and passage boundaries are made.
Everything later (search, citations, the provenance check, the reviewer's view) points back
to what this module produced. A model never supplies a hash or a boundary.
- Canonical text: one fixed form of the document, so an offset means the same thing
  every time. Line endings become "\\n", and Unicode is normalized (NFC). A version's
  canonical text never changes; a correction is a new version.
- Offsets count decoded characters from 0 (not bytes), and every interval is
  half-open: `start` is inside, `end` is outside. text[start:end] is the quoted text.
- A passage is a paragraph: text between blank lines, trimmed. Its id is p1, p2, ...
- A locator's offsets are for the whole document, and must sit inside the named passage.
"""
from __future__ import annotations
import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date as _date
from typing import Optional
from careconnect_lib.contracts import validate
from .schemas import schema
MAX_CHARS = 200_000
MAX_PASSAGES = 500
_DOC_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_SOURCE_TYPE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_SUBJECT = re.compile(r"^sk_[0-9a-f]{32}$")
# Control characters other than newline and tab have no place in a plain-text document.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# A paragraph runs from a non-space character to the last non-space character before a blank
# line (which may hold spaces or tabs, as may the end of the paragraph's last line) or the end.
# The optional middle is lazy (??) so a one-character paragraph isn't merged with the next.
_PARAGRAPH = re.compile(r"\S(?:.*?\S)??(?=[ \t]*\n[ \t]*\n|\s*\Z)", re.DOTALL)
class IngestError(ValueError):
    """A document can't be ingested. The message never contains document text."""
@dataclass(frozen=True)
class Passage:
    id: str
    start: int
    end: int
@dataclass(frozen=True)
class DocumentManifest:
    doc_id: str
    version: int
    subject_key: str
    source_type: str
    date: str
    sha256: str
    length: int
    passages: tuple[Passage, ...]
    references: tuple[str, ...] = ()
    def to_dict(self) -> dict:
        return {"doc_id": self.doc_id, "version": self.version, "subject_key": self.subject_key,
                "source_type": self.source_type, "date": self.date, "sha256": self.sha256, "length": self.length,
                "passages": [{"id": p.id, "start": p.start, "end": p.end} for p in self.passages],
                "references": list(self.references)}
    @classmethod
    def from_dict(cls, data: dict) -> "DocumentManifest":
        """Validates the shape and the rules a schema can't express."""
        validate(schema("document_manifest"), data)
        manifest = cls(data["doc_id"], data["version"], data["subject_key"], data["source_type"], data["date"],
                       data["sha256"], data["length"], tuple(Passage(p["id"], p["start"], p["end"]) for p in data["passages"]),
                       tuple(data.get("references") or ()))
        manifest._check_rules()
        return manifest
    def _check_rules(self) -> None:
        if self.version < 1:
            raise IngestError("version must be 1 or more")
        if self.length < 1 or self.length > MAX_CHARS:
            raise IngestError("length is out of range")
        try:
            _date.fromisoformat(self.date)
        except ValueError:
            raise IngestError("date is not a real date") from None
        if len(set(self.references)) != len(self.references) or self.doc_id in self.references:
            raise IngestError("references must be distinct and not name the document itself")
        last_end = 0
        for passage in self.passages:
            if not 0 <= passage.start < passage.end <= self.length or passage.start < last_end:
                raise IngestError("passages must be in order, not overlap, and sit inside the text")
            last_end = passage.end
    def passage(self, passage_id: str) -> Optional[Passage]:
        return next((p for p in self.passages if p.id == passage_id), None)
def canonicalize(raw: str | bytes) -> str:
    """The document's one canonical form. Raises IngestError for text that can't be a plain-text document."""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise IngestError("the document is not valid UTF-8") from None
    text = raw.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFC", text)
    if _CONTROL.search(text):
        raise IngestError("the document contains control characters")
    if not text.strip():
        raise IngestError("the document is empty")
    if len(text) > MAX_CHARS:
        raise IngestError(f"the document is longer than {MAX_CHARS} characters")
    return text
def split_passages(text: str) -> tuple[Passage, ...]:
    """Paragraphs of canonical text, in order, with their half-open spans."""
    passages = [Passage(f"p{i}", m.start(), m.end()) for i, m in enumerate(_PARAGRAPH.finditer(text), start=1)]
    if len(passages) > MAX_PASSAGES:
        raise IngestError(f"the document has more than {MAX_PASSAGES} passages")
    return tuple(passages)
def sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
def ingest(doc_id: str, version: int, subject_key: str, source_type: str, date: str, raw: str | bytes,
           references: tuple[str, ...] | list[str] = ()) -> tuple[str, DocumentManifest]:
    """(canonical text, manifest) for one document version."""
    if not _DOC_ID.match(doc_id or ""):
        raise IngestError("doc_id must be a lowercase identifier")
    if not _SUBJECT.match(subject_key or ""):
        raise IngestError("subject_key must be module 08's opaque subject key")
    if not _SOURCE_TYPE.match(source_type or ""):
        raise IngestError("source_type must be a lowercase identifier")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise IngestError("version must be a whole number, 1 or more")
    text = canonicalize(raw)
    manifest = DocumentManifest(doc_id, version, subject_key, source_type, date, sha256_of(text), len(text), split_passages(text),
                                tuple(references))
    if not all(isinstance(r, str) and _DOC_ID.match(r) for r in manifest.references):
        raise IngestError("references must be doc_ids")
    manifest._check_rules()
    return text, manifest
def passage_text(text: str, passage: Passage) -> str:
    return text[passage.start:passage.end]
def locator_ok(manifest: DocumentManifest, passage_id: str, start: int, end: int) -> bool:
    """True when [start, end) is a non-empty interval inside the named passage of this document."""
    passage = manifest.passage(passage_id)
    if passage is None or isinstance(start, bool) or isinstance(end, bool):
        return False
    if not isinstance(start, int) or not isinstance(end, int):
        return False
    return passage.start <= start < end <= passage.end
