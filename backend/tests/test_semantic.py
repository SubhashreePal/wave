"""Synthetic GitHub, SQLite, real temporary Qdrant, pinned tokenizer and stub vectors."""
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from qdrant_client import models as q
from sqlalchemy import select

from app.core.config import GitHubSettings
from app.core.errors import ApiError
from app.database.models import CodeChunk, Job, Repository, Snapshot, SourceFile
from app.database.storage import Storage
from app.database.vectors import Scope, VectorStore
from app.providers.base import ProviderError, Result
from app.providers.local import FastEmbedProvider
from app.services import ingestion as ops, jobs, semantic as sem
from app.services.retrieval import retrieve
from app.services.worker import Worker
from test_github import blob, fixture, mock_client
from test_ingestion import app, user, submit, take, REPOS, JOBS
from test_sessions import anyio_backend, engine, ME
from test_storage import local, embeddings

pytestmark = pytest.mark.anyio
BODY = b"# " + b"word " * 1200 + b"\r\ndef answer():\n    return 42\n"
VECTOR = [1.] + [0.] * 383


async def synthetic(client, **kwargs):
    async with mock_client(client.settings, fixture([blob("main.py", BODY)]), [], BODY) as upstream:
        return await retrieve(upstream, **kwargs)


class Encoder:
    def embed_documents(self, texts):
        return [VECTOR for _ in texts]

    async def embed(self, text, task):
        assert task == "RETRIEVAL_QUERY"
        return Result(VECTOR, None, 1)


@pytest.fixture
def worker(app, engine, local, embeddings, monkeypatch):
    with engine.connect() as conn:
        conn.connection.driver_connection.create_function("clock_timestamp", 0, lambda: jobs.utcnow().isoformat(" "))
    monkeypatch.setattr(sem, "BATCH", 2)
    storage = Storage()
    storage._encoder = Encoder()
    storage._vectors = VectorStore(local, embeddings)
    storage.vectors.initialize()
    try:
        yield Worker(app.state.transaction, storage, app.state.settings, fetch=synthetic,
                     github=GitHubSettings(_env_file=None, github_token=None))
    finally:
        storage.close()


async def stage(app, user, worker, old=None):
    row = (await user.post(f"{REPOS}/{old.repository_id}/reindex")).json() if old else await submit(user)
    ticket = take(app)
    await worker.process(ticket)
    job = (await user.get(JOBS + row["job_id"])).json()
    assert job["type"] == "index" and job["status"] == "queued", job
    return Scope(workspace_id=ticket.workspace, repository_id=row["repository_id"], snapshot_id=row["snapshot_id"])


async def lookup(w, scope, **kw):
    return await sem.search(w.transaction, w.storage, scope, "answer", **kw)


async def publish(app, user, worker):
    scope = await stage(app, user, worker)
    ticket = take(app)
    await worker.process(ticket)
    result = (await user.get(JOBS + str(ticket.job))).json()
    assert result["status"] == "succeeded", result
    assert result["progress"] == sem.progress(4, 4)["progress"]
    return scope


async def test_scoped_symbol_preview(app, user, worker):
    scope = await publish(app, user, worker)
    response = await user.get(f"/api/v1/snapshots/{scope.snapshot_id}")
    info = response.json()["summary"]
    assert info["symbol_preview"] == [{"path": "main.py", "name": "answer", "kind": "function"}]
    assert not info["more_symbols"]


async def test_traceable_same_line_and_isolation(app, user, worker):
    scope = await publish(app, user, worker)
    with worker.transaction() as db:
        rows = db.scalars(select(CodeChunk).order_by(CodeChunk.start_offset)).all()
        assert len({r.id for r in rows if r.start_line == r.end_line == 1}) == 3
        assert rows[-1].symbol == "answer"
    hits = await lookup(worker, scope)
    assert len(hits) == 4
    assert [h.provenance["chunk_id"] for h in hits] == sorted(h.provenance["chunk_id"] for h in hits)
    assert "".join(h.content for h in sorted(hits, key=lambda h: h.provenance["start_offset"])) == BODY.decode()
    for key in ("workspace_id", "repository_id", "snapshot_id"):
        with pytest.raises(ApiError, match="RESOURCE_NOT_FOUND"):
            await lookup(worker, scope.model_copy(update={key: uuid4()}))
    for k in (0, 21):
        with pytest.raises(ApiError):
            await lookup(worker, scope, k=k)
    with pytest.raises(ApiError):
        await sem.search(worker.transaction, worker.storage, scope, "a " * 512)
    with worker.transaction() as db:
        db.get(Snapshot, scope.snapshot_id).embedding_version = "other"
    with pytest.raises(ApiError, match="SNAPSHOT_NOT_READY"):
        await lookup(worker, scope)


async def test_admit_saved_source_and_retry_without_download(app, user, worker, monkeypatch):
    worker.index_sources = False
    row = await submit(user)
    first = take(app)
    await worker.process(first)
    scope = Scope(workspace_id=first.workspace, repository_id=row["repository_id"], snapshot_id=row["snapshot_id"])
    with worker.transaction() as db:
        jid = sem.admit(db, scope)
    worker.fetch = Mock(side_effect=AssertionError("Unexpected download"))
    encoder = worker.storage.encoder
    original = encoder.embed_documents
    monkeypatch.setattr(encoder, "embed_documents", Mock(side_effect=ProviderError("local_inference_failed")))
    await worker.process(take(app))
    with worker.transaction() as db:
        job = db.get(Job, jid)
        assert job.error_json["retryable"] and job.status == "queued"
        job.next_attempt_at = None
    monkeypatch.setattr(encoder, "embed_documents", original)
    await worker.process(take(app))
    assert len(await lookup(worker, scope)) == 4
    worker.fetch.assert_not_called()


async def test_rank_symbol_by_similarity(app, user, worker, monkeypatch):
    def encode(texts):
        return [VECTOR if "def answer" in t else [0., 1.] + [0.] * 382 for t in texts]

    monkeypatch.setattr(worker.storage.encoder, "embed_documents", encode)
    scope = await publish(app, user, worker)
    hit, = await lookup(worker, scope, min_score=.5)
    assert hit.provenance["symbol"] == "answer" and hit.score == pytest.approx(1)
    assert hit.content == "def answer():\n    return 42\n"


async def test_tampered_vectors_and_threshold(app, user, worker, monkeypatch):
    scope = await publish(app, user, worker)
    store = worker.storage.vectors
    hits = store.query_chunks(scope, VECTOR, 1, sem.chunking.VERSION)
    hits[0].score = .1
    monkeypatch.setattr(store, "query_chunks", lambda *args: hits)
    assert await lookup(worker, scope, min_score=.5) == []
    hits[0].payload = hits[0].payload | {"start_offset": 888}
    with pytest.raises(LookupError):
        await lookup(worker, scope)


async def test_substituted_point_cannot_publish(app, user, worker):
    scope = await stage(app, user, worker)
    ticket = take(app)
    analysis = sem.chunking.analyze_snapshot(await worker.call(sem.load, ticket))
    chunks = analysis.files[0].chunks
    await worker.call(sem.prepare, ticket, analysis, chunks)
    await worker.call(sem.write_batch, ticket, worker.storage, chunks[:2], [VECTOR]*2, 0)
    store = worker.storage.vectors
    client = store._connect()
    original = str(chunks[0].chunk_id)
    record, = client.retrieve(store.collection, ids=[original], with_payload=True)
    client.delete(store.collection, points_selector=q.PointIdsList(points=[original]))
    client.upsert(store.collection, points=[q.PointStruct(id=str(uuid4()), payload=record.payload, vector=VECTOR)])
    with pytest.raises(LookupError, match="Unexpected index point"):
        await worker.call(sem.write_batch, ticket, worker.storage, chunks[2:], [VECTOR]*2, 2)
    assert store.count_chunks(scope) == len(chunks)
    with pytest.raises(ApiError, match="SNAPSHOT_NOT_READY"):
        await lookup(worker, scope)


async def test_blob_changed_after_analysis(app, user, worker):
    scope = await stage(app, user, worker)
    ticket = take(app)
    analysis = sem.chunking.analyze_snapshot(await worker.call(sem.load, ticket))
    chunks = analysis.files[0].chunks
    await worker.call(sem.prepare, ticket, analysis, chunks)
    with worker.transaction() as db:
        db.scalar(select(SourceFile)).modified = True
    with pytest.raises(LookupError, match="Invalid chunk provenance"):
        await worker.call(sem.write_batch, ticket, worker.storage, chunks[:2], [VECTOR]*2, 0)
    assert worker.storage.vectors.count_chunks(scope) == 0


async def test_interrupted_batch_is_hidden_and_replayed(app, user, worker):
    scope = await stage(app, user, worker)
    first = take(app)
    analysis = sem.chunking.analyze_snapshot(await worker.call(sem.load, first))
    chunks = analysis.files[0].chunks
    await worker.call(sem.prepare, first, analysis, chunks)
    await worker.call(sem.write_batch, first, worker.storage, chunks[:2], [VECTOR]*2, 0)
    assert worker.storage.vectors.count_chunks(scope) == 2
    with pytest.raises(ApiError, match="SNAPSHOT_NOT_READY"):
        await lookup(worker, scope)
    with worker.transaction() as db:
        job = db.get(Job, first.job)
        assert job.result_json == sem.progress(2, 4)
        job.lease_until = jobs.utcnow() - timedelta(seconds=1)
    second = take(app)
    with pytest.raises(ops.LostLease):
        await worker.call(sem.write_batch, first, worker.storage, chunks[2:], [VECTOR]*2, 2)
    await worker.process(second)
    assert worker.storage.vectors.count_chunks(scope) == 4
    assert {h.provenance["chunk_id"] for h in await lookup(worker, scope)} == {str(c.chunk_id) for c in chunks}


@pytest.mark.parametrize("fail", [True, False])
async def test_replacement_and_cleanup(app, user, worker, fail, monkeypatch):
    old = await publish(app, user, worker)
    new = await stage(app, user, worker, old)
    assert await lookup(worker, old)
    with worker.transaction() as db:
        assert db.get(Repository, old.repository_id).active_snapshot_id == old.snapshot_id
    if fail:
        worker.retries = 0
        monkeypatch.setattr(worker.storage.encoder, "embed_documents",
                            Mock(side_effect=[[VECTOR]*2, ProviderError("local_inference_failed")]))
    ticket = take(app)
    await worker.process(ticket)
    if fail:
        assert worker.storage.vectors.count_chunks(new) == 2
        with worker.transaction() as db:
            job = db.get(Job, ticket.job)
            assert job.error_json["details"]["reason"] == "EMBEDDING_FAILED"
            job.next_attempt_at = None
        await worker.process(take(app))
        with worker.transaction() as db:
            assert db.get(Snapshot, new.snapshot_id).status == "failed"
            assert not db.scalar(select(CodeChunk).where(CodeChunk.snapshot_id == new.snapshot_id))
        assert worker.storage.vectors.count_chunks(new) == 0
    else:
        assert all(h.provenance["snapshot_id"] == str(new.snapshot_id) for h in await lookup(worker, new))
    assert await lookup(worker, old)
    with worker.transaction() as db:
        assert db.get(Repository, old.repository_id).active_snapshot_id == (old if fail else new).snapshot_id
    assert (await user.delete(ME if fail else f"{REPOS}/{old.repository_id}")).status_code == 202
    with pytest.raises(ApiError):
        await lookup(worker, old)
    await worker.process(take(app))
    with worker.transaction() as db:
        assert not db.scalar(select(CodeChunk))
    assert not any(worker.storage.vectors.count_chunks(s) for s in (old, new))


@pytest.mark.parametrize("bad", [[], [[0.]], [[float("nan")] * 384]])
async def test_batch_validation(embeddings, bad):
    encoder = FastEmbedProvider(embeddings)
    encoder._model = Mock()
    encoder._model.passage_embed.return_value = [Mock(tolist=lambda: v) for v in bad]
    with pytest.raises(ProviderError):
        encoder.embed_documents(["sample"])
    for inputs in (["a " * 512], ["ok"] * 17):
        with pytest.raises(ProviderError):
            encoder.embed_documents(inputs)
    assert encoder._model.passage_embed.call_count == 1
