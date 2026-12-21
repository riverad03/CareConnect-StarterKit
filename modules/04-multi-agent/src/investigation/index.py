"""The passage index: find passages by words, for one subject at a time.
It holds a bag of search words and offsets per passage: words, not sentences, with no order
and no context, and no text of the document. Text is read from the document store, by a
tool that checks scope again. The words still come from a document, so the table is encrypted
and its access is as tight as the documents'.
Scope is built into the shape: every item sits under its subject (pk SUBJECT#<subject_key>)
and a search reads one subject's partition. There is no call that searches across subjects,
so a query can't return another patient's passage however it is written.
Search is lexical (shared words), by design: cheap, explainable and enough for the synthetic
corpus. A query word also matches its plural or singular form ("seizure" finds "seizures"), because a
passage that says one while the query says the other was never found (gold run, December 2026). Its limits
(no other word forms, no synonyms, one token per run of CJK characters) are reported, not hidden.
Item layout (one table, shared with the task store):
    SUBJECT#<subject_key>   PASSAGE#<doc_id>#<version:06d>#<passage_id>    terms, source_type, date, start, end
"""
from __future__ import annotations
import base64
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional, Protocol
from .ingest import DocumentManifest, passage_text
MAX_LIMIT = 10
MIN_TERM = 2
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
_STOPWORDS = frozenset("a an and are as at be by for from has have in is it of on or that the to was were with".split())
class InvalidCursor(ValueError):
    """The cursor isn't from this query."""
@dataclass(frozen=True)
class Hit:
    doc_id: str
    version: int
    passage_id: str
    source_type: str
    date: str
    score: int          # how many of the query's distinct terms the passage shares
    start: int
    end: int
def terms(text: str) -> frozenset[str]:
    """Lowercase words of two or more characters, without common stopwords."""
    words = _TOKEN.findall(unicodedata.normalize("NFC", text).casefold())
    return frozenset(w for w in words if len(w) >= MIN_TERM and w not in _STOPWORDS)
def forms(term: str) -> frozenset[str]:
    """The word and its plain plural or singular: seizure/seizures, study/studies, infection/infections. Nothing cleverer."""
    out = {term}
    if term.endswith("ies") and len(term) > 4:
        out.add(term[:-3] + "y")
    elif term.endswith("s") and not term.endswith("ss") and len(term) > 3:
        out.add(term[:-1])
    if term.endswith("y") and len(term) > 3:
        out.add(term[:-1] + "ies")
    out.add(term + "s")
    return frozenset(out)
class PassageIndex(Protocol):
    def add(self, manifest: DocumentManifest, text: str) -> int: ...
    def search(self, subject_key: str, query: str, source_types: Optional[list[str]] = None, limit: int = 5,
               cursor: Optional[str] = None) -> tuple[list[Hit], Optional[str]]: ...
def _entries(manifest: DocumentManifest, text: str) -> list[dict]:
    out = []
    for passage in manifest.passages:
        found = terms(passage_text(text, passage))
        if found:       # a passage with no searchable words can't be found, so it isn't indexed
            out.append({"doc_id": manifest.doc_id, "version": manifest.version, "passage_id": passage.id,
                        "source_type": manifest.source_type, "date": manifest.date, "start": passage.start,
                        "end": passage.end, "terms": found})
    return out
def _query_id(query_terms: frozenset[str], source_types: Optional[list[str]]) -> str:
    material = json.dumps([sorted(query_terms), sorted(source_types or [])])
    return hashlib.sha256(material.encode()).hexdigest()[:16]
def _encode(offset: int, query_id: str) -> str:
    return base64.urlsafe_b64encode(json.dumps({"o": offset, "q": query_id}).encode()).decode().rstrip("=")
def _decode(cursor: str, query_id: str) -> int:
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        offset, bound = data["o"], data["q"]
    except Exception:     # noqa: BLE001 - any malformed cursor is just invalid
        raise InvalidCursor("not a cursor") from None
    if bound != query_id or isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise InvalidCursor("this cursor belongs to a different search")
    return offset
def _rank(entries: list[dict], query_terms: frozenset[str], source_types: Optional[list[str]]) -> list[Hit]:
    hits = []
    for e in entries:
        if source_types and e["source_type"] not in source_types:
            continue
        score = sum(1 for q in query_terms if forms(q) & e["terms"])     # each query word counts once, whichever form matched
        if score:
            hits.append(Hit(e["doc_id"], e["version"], e["passage_id"], e["source_type"], e["date"], score, e["start"], e["end"]))
    # Most shared words first, then newest, then a fixed order so pages never shuffle.
    return sorted(hits, key=lambda h: (-h.score, _neg(h.date), h.doc_id, -h.version, int(h.passage_id[1:])))
def _neg(date: str) -> tuple:
    return tuple(-ord(c) for c in date)       # newest date first when sorting ascending
def _page(hits: list[Hit], query_id: str, limit: int, cursor: Optional[str]) -> tuple[list[Hit], Optional[str]]:
    offset = _decode(cursor, query_id) if cursor else 0
    page = hits[offset:offset + limit]
    more = offset + limit < len(hits)
    return page, (_encode(offset + limit, query_id) if more else None)
def _prepare(query: str, limit: int, source_types: Optional[list[str]]) -> tuple[frozenset[str], str]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be a whole number from 1 to {MAX_LIMIT}")
    query_terms = terms(query or "")
    if not query_terms:
        raise ValueError("the query has no searchable words")
    return query_terms, _query_id(query_terms, source_types)
# ----------------------------------------------------------------------------- memory
class MemoryPassageIndex:
    def __init__(self) -> None:
        self._by_subject: dict[str, dict[tuple, dict]] = {}
    def add(self, manifest, text):
        entries = _entries(manifest, text)
        partition = self._by_subject.setdefault(manifest.subject_key, {})
        for e in entries:
            partition[(e["doc_id"], e["version"], e["passage_id"])] = e
        return len(entries)
    def search(self, subject_key, query, source_types=None, limit=5, cursor=None):
        query_terms, query_id = _prepare(query, limit, source_types)
        hits = _rank(list(self._by_subject.get(subject_key, {}).values()), query_terms, source_types)
        return _page(hits, query_id, limit, cursor)
# ----------------------------------------------------------------------------- DynamoDB
class DynamoPassageIndex:
    def __init__(self, table_name: str, client: Any = None):
        import boto3
        from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
        self.table = table_name
        self.client = client or boto3.client("dynamodb")
        self._ser, self._de = TypeSerializer(), TypeDeserializer()
    def add(self, manifest, text):
        entries = _entries(manifest, text)
        for e in entries:
            item = {"pk": f"SUBJECT#{manifest.subject_key}", "sk": f"PASSAGE#{e['doc_id']}#{e['version']:06d}#{e['passage_id']}",
                    "doc_id": e["doc_id"], "version": e["version"], "passage_id": e["passage_id"], "source_type": e["source_type"],
                    "date": e["date"], "start": e["start"], "end": e["end"], "terms": set(e["terms"])}
            self.client.put_item(TableName=self.table, Item={k: self._ser.serialize(v) for k, v in item.items()})
        return len(entries)
    def _partition(self, subject_key: str) -> list[dict]:
        found, start = [], None
        while True:
            args: dict = {"TableName": self.table, "ConsistentRead": True, "KeyConditionExpression": "pk = :pk AND begins_with(sk, :p)",
                          "ExpressionAttributeValues": {":pk": self._ser.serialize(f"SUBJECT#{subject_key}"), ":p": self._ser.serialize("PASSAGE#")}}
            if start:
                args["ExclusiveStartKey"] = start
            response = self.client.query(**args)
            for raw in response.get("Items", []):
                item = {k: self._de.deserialize(v) for k, v in raw.items()}
                found.append({"doc_id": item["doc_id"], "version": int(item["version"]), "passage_id": item["passage_id"],
                              "source_type": item["source_type"], "date": item["date"], "start": int(item["start"]),
                              "end": int(item["end"]), "terms": set(item["terms"])})
            start = response.get("LastEvaluatedKey")
            if not start:
                return found
    def search(self, subject_key, query, source_types=None, limit=5, cursor=None):
        query_terms, query_id = _prepare(query, limit, source_types)
        return _page(_rank(self._partition(subject_key), query_terms, source_types), query_id, limit, cursor)
