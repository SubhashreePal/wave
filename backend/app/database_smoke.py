"""Explicit Neon transaction and persistent local Qdrant smoke check."""
import argparse
import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from .core.config import EmbeddingSettings, VectorSettings
from .database.models import Job, Repository, Snapshot, SourceFile, Workspace, owned_snapshot
from .database.postgres import transaction
from .database.storage import Storage
from .database.vectors import COLLECTION, VERSION, Scope, Span, VectorStore
from .providers.local import FastEmbedProvider

DOCUMENT = "An empty list causes division by zero when computing the average."
CONTROL = "A gardener plants roses in spring."
QUERY = "Why does the average of an empty list fail?"


class SmokeStore(VectorStore):
    collection = COLLECTION + "_smoke"


class RollbackSmoke(Exception):
    pass


def verify(condition, label):
    if not condition:
        raise RuntimeError(label)
    print("PASS", label)


def reject(session, operation, code):
    try:
        with session.begin_nested():
            operation()
            session.flush()
    except IntegrityError as exc:
        if exc.orig.sqlstate == code:
            return
        raise
    raise RuntimeError("Constraint missing")


def seed(session):
    workspaces = [Workspace(session_hash=sha256(uuid4().bytes).hexdigest(),
                            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10))
                  for _ in range(2)]
    session.add_all(workspaces)
    session.flush()
    repos = [Repository(workspace_id=w.id, owner="synthetic", name="fixture") for w in workspaces]
    session.add_all(repos)
    session.flush()
    snapshots = [Snapshot(workspace_id=r.workspace_id, repository_id=r.id, branch="test",
                          commit_sha=sha256(uuid4().bytes).hexdigest()[:40],
                          status="ready", embedding_version=VERSION)
                 for r in (repos[0], repos[0], repos[1])]
    session.add_all(snapshots)
    session.flush()
    for snap in snapshots:
        for path, content in (("average.py", DOCUMENT), ("garden.py", CONTROL)):
            session.add(SourceFile(snapshot_id=snap.id, path=path, sanitized_text=content,
                                   content_hash=sha256(content.encode()).hexdigest(), line_count=1,
                                   language="Python", parse_status="pending"))
    repos[0].active_snapshot_id = snapshots[0].id
    session.flush()
    return [Scope(workspace_id=s.workspace_id, repository_id=s.repository_id, snapshot_id=s.id)
            for s in snapshots]


def sql_checks(session, scopes):
    a, _, b = scopes
    verify(session.scalar(owned_snapshot(b.workspace_id, a.repository_id, a.snapshot_id)) is None,
           "foreign workspace lookup denied")
    reject(session, lambda: session.add(Job(workspace_id=b.workspace_id,
                                           snapshot_id=a.snapshot_id, type="test")), "23503")
    repo = session.get(Repository, a.repository_id)
    reject(session, lambda: setattr(repo, "active_snapshot_id", b.snapshot_id), "23503")
    job = Job(workspace_id=a.workspace_id, snapshot_id=a.snapshot_id, type="test")
    session.add(job)
    session.flush()
    reject(session, lambda: session.add(Job(workspace_id=a.workspace_id, type="test")), "23505")
    verify(job.status == "queued", "ownership constraints, queued job and active job uniqueness")
    job.stage = "synthetic"
    session.flush()
    session.refresh(job)
    verify(job.stage == "synthetic", "job update and read")
    session.delete(job)
    session.flush()
    verify(session.get(Job, job.id) is None, "job delete")


def vector_checks(session, store, scopes, vectors):
    document, control, query = vectors
    a, other, foreign = scopes
    span = Span(file_path="average.py", start_line=1, end_line=1, chunker_version="synthetic-v1")
    control_span = span.model_copy(update={"file_path": "garden.py"})
    store.initialize()
    store.initialize()
    try:
        ids = [store.put(session, scope, span, document) for scope in scopes]
        store.put(session, a, control_span, control)
        verify(store.put(session, a, span, document) == ids[0], "repeat upsert deterministic")
        hits = store.search(session, a, query)
        verify(len(hits) == 2 and str(hits[0].id) == ids[0] and hits[0].score > hits[1].score,
               "four distinct points, scoped ranking and metadata")
        print("cosine scores", [round(hit.score, 6) for hit in hits])
        store.close()
        store.initialize()
        for scope, point in zip(scopes, ids, strict=True):
            hits = store.search(session, scope, query)
            verify(len(hits) == (2 if scope == a else 1) and str(hits[0].id) == point,
                   "reopened persistent scope")
        forged = a.model_copy(update={"workspace_id": foreign.workspace_id})
        for operation in (lambda: store.search(session, forged, query),
                          lambda: store.delete_snapshot(session, forged)):
            try:
                operation()
            except LookupError:
                continue
            raise RuntimeError("Foreign scope accepted")
        verify(len(store.search(session, a, query)) == 2, "foreign read and deletion denied")
        store.delete_snapshot(session, a)
        verify(not store.search(session, a, query) and len(store.search(session, other, query)) == 1
               and len(store.search(session, foreign, query)) == 1, "isolated deletion")
    finally:
        for scope in scopes:
            store.delete_snapshot(session, scope)
        store.close()
        verify(all(not store.search(session, scope, query) for scope in scopes),
               "all synthetic vectors removed after reopening")


async def embed(settings):
    provider = FastEmbedProvider(settings)
    return [(await provider.embed(value, task)).value for value, task in [
        (DOCUMENT, "RETRIEVAL_DOCUMENT"), (CONTROL, "RETRIEVAL_DOCUMENT"), (QUERY, "RETRIEVAL_QUERY")
    ]]


def main():
    settings = VectorSettings()
    if settings.qdrant_mode != "local":
        raise RuntimeError("Local mode required")
    embeddings = EmbeddingSettings()
    vectors = asyncio.run(embed(embeddings))
    print("FastEmbed dimensions", [len(v) for v in vectors])
    storage = Storage()
    store = SmokeStore(settings, embeddings)
    try:
        storage.check_postgres()
        try:
            with transaction(storage.engine) as session:
                verify(session.scalar(text("SELECT 1")) == 1, "Neon SELECT 1 and migrated schema")
                scopes = seed(session)
                sql_checks(session, scopes)
                vector_checks(session, store, scopes, vectors)
                raise RollbackSmoke
        except RollbackSmoke:
            pass
        with transaction(storage.engine) as session:
            ids = [s.workspace_id for s in scopes]
            verify(session.scalar(select(Workspace.id).where(Workspace.id.in_(ids))) is None,
                   "transaction rollback and synthetic SQL cleanup")
    finally:
        store.close()
        storage.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.parse_args()
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"Database smoke failed ({type(exc).__name__})") from None
