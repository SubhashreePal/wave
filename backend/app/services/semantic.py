"""Build unpublished snapshot indexes and hydrate only SQL-authorized hits."""
import asyncio
import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, select, update

from ..core.errors import ApiError
from ..database.models import CodeChunk, Repository, Snapshot, SourceFile, Workspace, owned_snapshot
from ..database.vectors import META, VERSION, Scope
from ..providers.base import validate_vector
from . import chunking, ingestion as ops, jobs
from .sessions import IDLE
from .source_policy import source_lines
from .sources import blob_hash, read_sources

BATCH = 16
INDEX = META | {"chunker_version": chunking.VERSION, "dimensions": 384}


def schedule(job, snapshot):
    """Hand off the existing admission and receipt atomically at source commit."""
    if snapshot.status != "ingested" or job.snapshot_id != snapshot.id or job.workspace_id != snapshot.workspace_id:
        raise ValueError("Invalid index admission")
    snapshot.status, snapshot.embedding_version = "indexing", VERSION
    job.type, job.status, job.stage = "index", "queued", "index_queued"
    job.attempts = 0
    job.input_json = {}
    job.lease_owner = job.lease_until = job.result_json = job.error_json = job.next_attempt_at = None


def admit(db, scope: Scope):
    """Explicit internal admission for a previously ingested source-only snapshot."""
    jobs.lock_workspace(db, scope.workspace_id)
    snap = jobs.require(db.scalar(owned_snapshot(scope.workspace_id, scope.repository_id, scope.snapshot_id)
                                 .where(Workspace.last_seen_at > jobs.utcnow() - IDLE)))
    if snap.status != "ingested" or db.get(Repository, scope.repository_id).active_snapshot_id != snap.id:
        raise ApiError("SNAPSHOT_NOT_READY")
    job = jobs.create_job(db, scope.workspace_id, "index", snap.id)
    schedule(job, snap)
    return job.id


def candidate(db, ticket):
    job = ops.fence(db, ticket)
    snap = db.scalar(jobs.snapshots(ticket.workspace).where(Snapshot.id == job.snapshot_id,
                     Snapshot.status == "indexing", Snapshot.embedding_version == VERSION))
    if not snap or job.type != "index":
        raise ops.LostLease
    return job, snap, Scope(workspace_id=ticket.workspace, repository_id=snap.repository_id, snapshot_id=snap.id)


def load(db, ticket):
    _, snap, _ = candidate(db, ticket)
    return read_sources(db, ticket.workspace, snap.repository_id, snap.id, indexing=True)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def progress(done, total):
    return {"progress": {"completed": done, "total": total, "unit": "chunks"}}


def prepare(db, ticket, analysis, chunks):
    job, snap, scope = candidate(db, ticket)
    if not chunks:
        raise ValueError("No indexable chunks")
    db.execute(delete(CodeChunk).where(CodeChunk.snapshot_id == snap.id))
    by_status = {}
    for file in analysis.files:
        s = file.source
        if (s.workspace_id, s.repository_id, s.snapshot_id, s.commit_sha) != (
                scope.workspace_id, scope.repository_id, snap.id, snap.commit_sha):
            raise ops.LostLease
        by_status.setdefault(file.structure.status, []).append(s.source_file_id)
    for status, ids in by_status.items():
        db.execute(update(SourceFile).where(SourceFile.snapshot_id == snap.id, SourceFile.id.in_(ids))
                   .values(parse_status=status))
    db.add_all([CodeChunk(id=c.chunk_id, snapshot_id=snap.id, source_file_id=c.source.source_file_id,
                          symbol=c.symbol.qualified_name if c.symbol else None,
                          symbol_type=c.symbol.kind if c.symbol else None, start_line=c.start_line,
                          end_line=c.end_line, start_offset=c.start_offset, end_offset=c.end_offset,
                          content_hash=digest(c.content), chunker_version=c.chunker_version,
                          token_count=c.token_count) for c in chunks])
    summary = analysis.summary
    snap.summary_json = summary | {"index": INDEX}
    snap.coverage_json = snap.coverage_json | {"chunks": len(chunks), "indexed_chunks": 0,
                                               "parse_status": summary["parse_status"]}
    job.stage, job.result_json = "embedding", progress(0, len(chunks))
    db.flush()
    ops.fence(db, ticket)


def hydrate(db, scope, sha, ids):
    """Validate offsets, deterministic identity and both source and slice digests."""
    rows = db.execute(select(CodeChunk, SourceFile).join(SourceFile, SourceFile.id == CodeChunk.source_file_id)
                      .where(CodeChunk.snapshot_id == scope.snapshot_id, SourceFile.snapshot_id == scope.snapshot_id,
                             CodeChunk.id.in_(ids)))
    found = {}
    for row, src in rows:
        text = src.sanitized_text
        a, b = row.start_offset, row.end_offset
        part = text[a:b]
        partial = (a > 0 and text[a-1:a] not in ("\r", "\n")) or (
            b < len(text) and text[b-1:b] not in ("\r", "\n"))
        expected = chunking.chunk_uuid(scope.snapshot_id, src.path, row.start_line, row.end_line,
                                       src.content_hash, a, b, partial)
        raw = (b"\xef\xbb\xbf" if src.modified else b"") + text.encode()
        if (blob_hash(raw) != src.blob_sha or not src.sanitized or src.modified is None or not src.blob_sha or expected != row.id
                or row.chunker_version != chunking.VERSION or not 0 <= a < b <= len(text)
                or source_lines(text[:a]+"x") != row.start_line or source_lines(text[:b]) != row.end_line
                or digest(part) != row.content_hash or digest(text) != src.content_hash):
            raise LookupError("Invalid chunk provenance")
        payload = scope.model_dump(mode="json") | INDEX | {
            "chunk_id": str(row.id), "source_file_id": str(src.id), "commit_sha": sha,
            "file_path": src.path, "start_line": row.start_line, "end_line": row.end_line,
            "start_offset": a, "end_offset": b, "symbol": row.symbol, "symbol_type": row.symbol_type,
            "blob_sha": src.blob_sha, "sanitized": src.sanitized, "modified": src.modified,
            "content_hash": row.content_hash, "source_hash": src.content_hash,
        }
        found[row.id] = (payload, part)
    if set(found) != set(ids):
        raise LookupError("Unknown chunk")
    return found


def write_batch(db, ticket, storage, chunks, vectors, completed):
    job, snap, scope = candidate(db, ticket)
    total = snap.coverage_json["chunks"]
    if job.result_json != progress(completed, total):
        raise ops.LostLease
    records = hydrate(db, scope, snap.commit_sha, [c.chunk_id for c in chunks])
    payloads = [records[c.chunk_id][0] for c in chunks]
    if any(records[c.chunk_id][1] != c.content for c in chunks):
        raise LookupError("Source changed")
    # Serialize the external write with cancellation and takeover. Inference has
    # already finished outside the transaction. A rollback leaves hidden points.
    storage.vectors.write_chunks(scope, payloads, vectors)
    ops.fence(db, ticket)
    completed += len(chunks)
    job.result_json = progress(completed, total)
    snap.coverage_json = snap.coverage_json | {"indexed_chunks": completed}
    if completed < total:
        return
    ids = set(db.scalars(select(CodeChunk.id).where(CodeChunk.snapshot_id == snap.id)))
    if completed != total or len(ids) != total:
        raise LookupError("Index incomplete")
    storage.vectors.verify_ids(scope, ids)
    repo = db.get(Repository, snap.repository_id)
    ops.fence(db, ticket)
    snap.coverage_json = snap.coverage_json | {"indexed_chunks": total,
        "indexed": snap.coverage_json["included"] - len(snap.summary_json["empty_files"])}
    snap.status, repo.active_snapshot_id = "ready", snap.id
    ops.finish(job, progress(total, total) | {"type": "snapshot", "id": str(snap.id)})


async def build(worker, ticket):
    sources = await worker.call(load, ticket)
    analysis = await asyncio.to_thread(chunking.analyze_snapshot, sources)
    chunks = [c for f in analysis.files for c in f.chunks]
    await worker.call(prepare, ticket, analysis, chunks)
    for offset in range(0, len(chunks), BATCH):
        batch = chunks[offset:offset+BATCH]
        vectors = await asyncio.to_thread(worker.storage.encoder.embed_documents,
                                          [c.embedding_input for c in batch])
        await worker.call(write_batch, ticket, worker.storage, batch, vectors, offset)


def failed(db, ticket, retries, code):
    job, snap, _ = candidate(db, ticket)
    if ticket.discard:
        job.error_json = ops.error("STORAGE_UNAVAILABLE", True, {"stage": "discarding"})
    else:
        retry = job.attempts <= retries and code != "INVALID_INPUT"
        job.error_json = ops.error("INDEX_FAILED", retry, {"stage": job.stage, "reason": code})
        if not retry:
            job.input_json = {"discard": job.error_json}
    job.status, job.stage = "queued", "retry_wait"
    job.lease_owner = job.lease_until = None
    job.next_attempt_at = ops.now(db) + timedelta(seconds=2**min(job.attempts, 8) + random.random())


def discard(db, ticket, storage):
    job, snap, scope = candidate(db, ticket)
    failure = job.input_json["discard"]
    storage.vectors.discard_index(db, scope)
    db.execute(delete(CodeChunk).where(CodeChunk.snapshot_id == snap.id))
    ops.fence(db, ticket)
    snap.status = job.status = job.stage = "failed"
    snap.coverage_json = snap.coverage_json | {"indexed_chunks": 0, "indexed": 0, "index_failed": True}
    job.error_json = failure
    job.result_json = None
    job.lease_owner = job.lease_until = None


@dataclass(frozen=True)
class Hit:
    score: float
    provenance: dict
    content: str = field(repr=False)


def ready(db, scope):
    snap = jobs.require(db.scalar(owned_snapshot(scope.workspace_id, scope.repository_id, scope.snapshot_id)
                                 .where(Workspace.last_seen_at > jobs.utcnow() - IDLE)
                                 .execution_options(populate_existing=True)))
    coverage = snap.coverage_json or {}
    if (snap.status != "ready" or not snap.commit_sha or snap.embedding_version != VERSION
            or not coverage.get("chunks") or coverage["chunks"] != coverage.get("indexed_chunks")
            or (snap.summary_json or {}).get("index") != INDEX):
        raise ApiError("SNAPSHOT_NOT_READY")
    return snap.commit_sha


async def search(transaction, storage, scope: Scope, query: str, *, k=5, min_score=None) -> list[Hit]:
    """Internal retrieval. Supply workspace identity from the authenticated session."""
    if (not isinstance(query, str) or len(query) > 2000 or not query.strip()
            or type(k) is not int or not 1 <= k <= 20
            or (min_score is not None and (type(min_score) not in (int, float) or not -1 <= min_score <= 1))):
        raise ApiError("VALIDATION_ERROR")

    def authorize():
        with transaction() as db:
            return ready(db, scope)

    def retrieve(vector):
        hits = storage.vectors.query_chunks(scope, vector, k, chunking.VERSION)
        with transaction() as db:
            sha = ready(db, scope)
            ids = [UUID(str(h.id)) for h in hits]
            records = hydrate(db, scope, sha, ids)
            results = []
            for hit, key in zip(hits, ids, strict=True):
                payload, content = records[key]
                if hit.payload != payload or not math.isfinite(hit.score):
                    raise LookupError("Unverified search hit")
                if min_score is None or hit.score >= min_score:
                    results.append(Hit(hit.score, payload, content))
            return sorted(results, key=lambda h: (-h.score, h.provenance["chunk_id"]))

    await asyncio.to_thread(authorize)
    if await asyncio.to_thread(chunking.count_tokens, query) > chunking.LIMIT:
        raise ApiError("VALIDATION_ERROR")
    result = await storage.encoder.embed(query, "RETRIEVAL_QUERY")
    return await asyncio.to_thread(retrieve, validate_vector(result.value, 384))
