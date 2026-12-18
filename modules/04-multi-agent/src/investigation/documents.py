"""Where documents and evidence packets are kept.
Two stores, one interface each, and two implementations (memory for tests and the local
simulator, S3 for AWS). The same tests (tests/test_documents.py) run against both.
DocumentStore: canonical text and manifest, written once per (subject, document, version).
  A version never changes. Putting the same text again does nothing; putting different
  text under an existing version is refused (a correction is a new version).
  S3 keys: documents/<subject_key>/<doc_id>/v<version>/{text.txt,manifest.json}
PacketStore: the protected evidence packets, which hold quotations and interpretations.
  They live here and nowhere else (never in events, queues, logs or execution history),
  under their own prefix so a lifecycle rule can expire them.
  It also keeps each task's tool trace: which tools ran and which documents and passages they
  touched, by alias, version and passage ID. No text and no queries, so a replay can say what
  was looked at without showing it.
  A packet that fails the scope checks is quarantined: moved out of packets/ so nothing on the review side can read it.
  Review material (the evidence snapshot a reviewer sees, the reviewer's rationale, the final result) is kept as records.
  S3 keys: packets/<task_id>.json, traces/<task_id>.json, quarantine/<task_id>.json, records/<kind>/<task_id>.json
Reads are always by subject: there is no call that lists or fetches across subjects.
"""
from __future__ import annotations
import json
import re
from typing import Any, Optional, Protocol
from .ingest import DocumentManifest, IngestError, sha256_of
_TASK_ID = re.compile(r"^tsk_[A-Za-z0-9_-]{32}$")
class ImmutableVersion(ValueError):
    """Different text was offered for a document version that already exists."""
class DocumentStore(Protocol):
    def put(self, text: str, manifest: DocumentManifest) -> bool: ...
    def manifest(self, subject_key: str, doc_id: str, version: int) -> Optional[DocumentManifest]: ...
    def text(self, subject_key: str, doc_id: str, version: int) -> Optional[str]: ...
    def versions(self, subject_key: str, doc_id: str) -> list[int]: ...
    def documents(self, subject_key: str) -> list[tuple[str, int]]: ...
class PacketStore(Protocol):
    def put(self, task_id: str, packet: dict) -> None: ...
    def get(self, task_id: str) -> Optional[dict]: ...
    def delete(self, task_id: str) -> None: ...
    def put_trace(self, task_id: str, trace: list) -> None: ...
    def get_trace(self, task_id: str) -> Optional[list]: ...
    def quarantine(self, task_id: str) -> bool: ...
    def get_quarantined(self, task_id: str) -> Optional[dict]: ...
    def put_record(self, kind: str, task_id: str, data: dict) -> None: ...
    def get_record(self, kind: str, task_id: str) -> Optional[dict]: ...
RECORD_KINDS = ("evidence", "review", "result")      # what the review side keeps for a task; all protected
def _kind(kind: str) -> str:
    if kind not in RECORD_KINDS:
        raise ValueError("not a record kind")
    return kind
def _check_put(text: str, manifest: DocumentManifest) -> None:
    """The manifest must describe exactly this text: the hash and length come from ingest, never from the caller."""
    if sha256_of(text) != manifest.sha256 or len(text) != manifest.length:
        raise IngestError("the manifest doesn't match the text")
def _key(subject_key: str, doc_id: str, version: int) -> str:
    return f"documents/{subject_key}/{doc_id}/v{version}"
def _task(task_id: str) -> str:
    if not _TASK_ID.match(task_id or ""):
        raise ValueError("not a task ID")
    return task_id
# ----------------------------------------------------------------------------- memory
class MemoryDocumentStore:
    def __init__(self) -> None:
        self._docs: dict[tuple[str, str, int], tuple[str, dict]] = {}
    def put(self, text, manifest):
        _check_put(text, manifest)
        key = (manifest.subject_key, manifest.doc_id, manifest.version)
        if key in self._docs:
            if self._docs[key][1]["sha256"] == manifest.sha256:
                return False
            raise ImmutableVersion("that version already exists with different text")
        self._docs[key] = (text, manifest.to_dict())
        return True
    def manifest(self, subject_key, doc_id, version):
        found = self._docs.get((subject_key, doc_id, version))
        return DocumentManifest.from_dict(found[1]) if found else None
    def text(self, subject_key, doc_id, version):
        found = self._docs.get((subject_key, doc_id, version))
        return found[0] if found else None
    def versions(self, subject_key, doc_id):
        return sorted(v for (s, d, v) in self._docs if s == subject_key and d == doc_id)
    def documents(self, subject_key):
        return sorted((d, v) for (s, d, v) in self._docs if s == subject_key)
class MemoryPacketStore:
    def __init__(self) -> None:
        self._packets: dict[str, str] = {}
        self._traces: dict[str, str] = {}
        self._sealed: dict[str, str] = {}
        self._records: dict[tuple[str, str], str] = {}
    def put(self, task_id, packet):
        self._packets[_task(task_id)] = json.dumps(packet, sort_keys=True)
    def get(self, task_id):
        raw = self._packets.get(_task(task_id))
        return json.loads(raw) if raw is not None else None
    def delete(self, task_id):
        self._packets.pop(_task(task_id), None)
        self._traces.pop(task_id, None)
        for kind in RECORD_KINDS:
            self._records.pop((kind, task_id), None)
    def put_record(self, kind, task_id, data):
        self._records[(_kind(kind), _task(task_id))] = json.dumps(data, sort_keys=True)
    def get_record(self, kind, task_id):
        raw = self._records.get((_kind(kind), _task(task_id)))
        return json.loads(raw) if raw is not None else None
    def quarantine(self, task_id):
        """Seal a packet: move it where the review side doesn't read. Returns False when there was no packet."""
        raw = self._packets.pop(_task(task_id), None)
        if raw is None:
            return False
        self._sealed[task_id] = raw
        return True
    def get_quarantined(self, task_id):
        raw = self._sealed.get(_task(task_id))
        return json.loads(raw) if raw is not None else None
    def put_trace(self, task_id, trace):
        self._traces[_task(task_id)] = json.dumps(trace, sort_keys=True)
    def get_trace(self, task_id):
        raw = self._traces.get(_task(task_id))
        return json.loads(raw) if raw is not None else None
# ----------------------------------------------------------------------------- S3
def _missing(exc: Exception) -> bool:
    return getattr(exc, "response", {}).get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound")
class S3DocumentStore:
    """Encrypted, versioned bucket. The bucket's own default encryption (the module's KMS key) applies."""
    def __init__(self, bucket: str, client: Any = None):
        import boto3
        self.bucket = bucket
        self.client = client or boto3.client("s3")
    def _read(self, key: str) -> Optional[bytes]:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as exc:     # noqa: BLE001
            if _missing(exc):
                return None
            raise
    def put(self, text, manifest):
        _check_put(text, manifest)
        base = _key(manifest.subject_key, manifest.doc_id, manifest.version)
        existing = self._read(f"{base}/manifest.json")
        if existing is not None:
            if json.loads(existing)["sha256"] == manifest.sha256:
                return False
            raise ImmutableVersion("that version already exists with different text")
        # Text first, manifest last: a version exists only once its manifest does.
        self.client.put_object(Bucket=self.bucket, Key=f"{base}/text.txt", Body=text.encode("utf-8"),
                               ContentType="text/plain; charset=utf-8")
        self.client.put_object(Bucket=self.bucket, Key=f"{base}/manifest.json",
                               Body=json.dumps(manifest.to_dict(), sort_keys=True).encode("utf-8"), ContentType="application/json")
        return True
    def manifest(self, subject_key, doc_id, version):
        raw = self._read(f"{_key(subject_key, doc_id, version)}/manifest.json")
        return DocumentManifest.from_dict(json.loads(raw)) if raw is not None else None
    def text(self, subject_key, doc_id, version):
        raw = self._read(f"{_key(subject_key, doc_id, version)}/text.txt")
        return raw.decode("utf-8") if raw is not None else None
    def _list(self, prefix: str) -> list[str]:
        keys, token = [], None
        while True:
            args = {"Bucket": self.bucket, "Prefix": prefix, **({"ContinuationToken": token} if token else {})}
            response = self.client.list_objects_v2(**args)
            keys += [item["Key"] for item in response.get("Contents", [])]
            token = response.get("NextContinuationToken")
            if not token:
                return keys
    def versions(self, subject_key, doc_id):
        prefix = f"documents/{subject_key}/{doc_id}/v"
        found = {int(m.group(1)) for k in self._list(prefix) if (m := re.match(re.escape(prefix) + r"(\d+)/manifest\.json$", k))}
        return sorted(found)
    def documents(self, subject_key):
        prefix = f"documents/{subject_key}/"
        found = {(m.group(1), int(m.group(2))) for k in self._list(prefix)
                 if (m := re.match(re.escape(prefix) + r"([a-z][a-z0-9_]*)/v(\d+)/manifest\.json$", k))}
        return sorted(found)
class S3PacketStore:
    def __init__(self, bucket: str, client: Any = None):
        import boto3
        self.bucket = bucket
        self.client = client or boto3.client("s3")
    def put(self, task_id, packet):
        self.client.put_object(Bucket=self.bucket, Key=f"packets/{_task(task_id)}.json",
                               Body=json.dumps(packet, sort_keys=True).encode("utf-8"), ContentType="application/json")
    def get(self, task_id):
        try:
            return json.loads(self.client.get_object(Bucket=self.bucket, Key=f"packets/{_task(task_id)}.json")["Body"].read())
        except ValueError:
            raise
        except Exception as exc:     # noqa: BLE001
            if _missing(exc):
                return None
            raise
    def delete(self, task_id):
        self.client.delete_object(Bucket=self.bucket, Key=f"packets/{_task(task_id)}.json")
        self.client.delete_object(Bucket=self.bucket, Key=f"traces/{task_id}.json")
        for kind in RECORD_KINDS:
            self.client.delete_object(Bucket=self.bucket, Key=f"records/{kind}/{task_id}.json")
    def put_record(self, kind, task_id, data):
        self.client.put_object(Bucket=self.bucket, Key=f"records/{_kind(kind)}/{_task(task_id)}.json",
                               Body=json.dumps(data, sort_keys=True).encode("utf-8"), ContentType="application/json")
    def get_record(self, kind, task_id):
        try:
            return json.loads(self.client.get_object(Bucket=self.bucket, Key=f"records/{_kind(kind)}/{_task(task_id)}.json")["Body"].read())
        except ValueError:
            raise
        except Exception as exc:     # noqa: BLE001
            if _missing(exc):
                return None
            raise
    def quarantine(self, task_id):
        packet = self.get(task_id)
        if packet is None:
            return False
        self.client.put_object(Bucket=self.bucket, Key=f"quarantine/{task_id}.json",
                               Body=json.dumps(packet, sort_keys=True).encode("utf-8"), ContentType="application/json")
        self.client.delete_object(Bucket=self.bucket, Key=f"packets/{task_id}.json")
        return True
    def get_quarantined(self, task_id):
        try:
            return json.loads(self.client.get_object(Bucket=self.bucket, Key=f"quarantine/{_task(task_id)}.json")["Body"].read())
        except ValueError:
            raise
        except Exception as exc:     # noqa: BLE001
            if _missing(exc):
                return None
            raise
    def put_trace(self, task_id, trace):
        self.client.put_object(Bucket=self.bucket, Key=f"traces/{_task(task_id)}.json",
                               Body=json.dumps(trace, sort_keys=True).encode("utf-8"), ContentType="application/json")
    def get_trace(self, task_id):
        try:
            return json.loads(self.client.get_object(Bucket=self.bucket, Key=f"traces/{_task(task_id)}.json")["Body"].read())
        except ValueError:
            raise
        except Exception as exc:     # noqa: BLE001
            if _missing(exc):
                return None
            raise
