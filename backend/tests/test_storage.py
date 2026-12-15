from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from qdrant_client import models as q

from app.core import config
from app.core.config import EmbeddingSettings, PostgresSettings, VectorSettings
from app.database.postgres import connection_url
from app.database.storage import Storage
from app.database.vectors import COLLECTION, META, Scope, Span, VectorStore
from app.main import app, storage


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    for key in VectorSettings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)
    return VectorSettings(_env_file=None)


@pytest.fixture
def embeddings():
    return EmbeddingSettings(_env_file=None, embedding_provider="fastembed",
                             embedding_model="BAAI/bge-small-en-v1.5", embedding_dimension=384)


def test_local_path_and_cloud_requirements(local, tmp_path):
    assert local.qdrant_local_path == tmp_path / ".qdrant-data"
    assert local.qdrant_api_key is None and local.qdrant_url is None
    with pytest.raises(ValidationError):
        VectorSettings(_env_file=None, qdrant_local_path="../outside")
    with pytest.raises(ValidationError):
        VectorSettings(_env_file=None, qdrant_mode="cloud")
    with pytest.raises(ValidationError):
        VectorSettings(_env_file=None, qdrant_mode="cloud", qdrant_url="http://example.org",
                       qdrant_api_key="synthetic-only")


def test_cloud_client_mock(local, embeddings, monkeypatch):
    factory = Mock()
    monkeypatch.setattr("app.database.vectors.QdrantClient", factory)
    settings = VectorSettings(_env_file=None, qdrant_mode="cloud", qdrant_url="https://example.org",
                              qdrant_api_key="synthetic-only")
    store = VectorStore(settings, embeddings)
    assert store._connect() is store._connect()
    assert "synthetic-only" not in repr(settings)
    factory.assert_called_once()
    assert "path" not in factory.call_args.kwargs
    store.close()


def test_neon_url_and_tls(monkeypatch):
    monkeypatch.delenv("DATABASE_DIRECT_URL", raising=False)
    url = "postgresql://user:synthetic@ep-test-pooler.region.neon.tech/test"
    settings = PostgresSettings(_env_file=None, database_url=url + "?sslmode=require")
    assert connection_url(settings).host == "ep-test-pooler.region.neon.tech"
    assert connection_url(settings, direct=True).host == "ep-test.region.neon.tech"
    assert "synthetic" not in repr(settings)
    with pytest.raises(ValueError):
        connection_url(PostgresSettings(_env_file=None, database_url=url))


def test_persistent_collection_and_shared_client(local, embeddings, monkeypatch):
    monkeypatch.setattr("app.database.storage.VectorSettings", lambda: local)
    monkeypatch.setattr("app.database.storage.EmbeddingSettings", lambda: embeddings)
    owner = Storage()
    try:
        store = owner.vectors
        store.initialize()
        store.initialize()
        assert owner.vectors is store
        assert store._connect() is store._connect()
        owner.close()
        owner.vectors.check()
    finally:
        owner.close()


@pytest.mark.parametrize("size,metric,meta", [
    (768, q.Distance.COSINE, META), (384, q.Distance.DOT, META),
    (384, q.Distance.COSINE, META | {"revision": "other"}),
    (384, q.Distance.COSINE, None),
])
def test_existing_incompatible_collection_preserved(local, embeddings, size, metric, meta):
    store = VectorStore(local, embeddings)
    try:
        client = store._connect()
        client.create_collection(COLLECTION, vectors_config=q.VectorParams(size=size, distance=metric),
                                 metadata=meta)
        client.upsert(COLLECTION, [q.PointStruct(id=1, vector=[0.1] * size)])
        with pytest.raises(ValueError, match="Incompatible"):
            store.initialize()
        assert client.count(COLLECTION).count == 1
        assert client.get_collection(COLLECTION).config.metadata == meta
    finally:
        store.close()


def test_deterministic_ids():
    scope = Scope(workspace_id=uuid4(), repository_id=uuid4(), snapshot_id=uuid4())
    span = Span(file_path="test.py", start_line=1, end_line=3, chunker_version="v1")
    expected = span.point_id(scope, "hash")
    assert expected == span.point_id(scope, "hash")
    assert expected != span.point_id(scope, "other")
    assert expected != span.point_id(scope.model_copy(update={"snapshot_id": uuid4()}), "hash")
    assert expected != span.model_copy(update={"chunker_version": "v2"}).point_id(scope, "hash")


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
@pytest.mark.parametrize("pg,vector", [(True, True), (False, True), (True, False), (False, False)])
async def test_readiness_and_health(monkeypatch, anyio_backend, pg, vector):
    error = RuntimeError("synthetic-private-detail")
    postgres = Mock(side_effect=None if pg else error)
    vectors = Mock()
    vectors.check.side_effect = None if vector else error
    monkeypatch.setattr(storage, "check_postgres", postgres)
    monkeypatch.setattr(storage, "_vectors", vectors)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/health")).json() == {"status": "ok"}
        postgres.assert_not_called()
        vectors.check.assert_not_called()
        response = await client.get("/ready")
    assert response.status_code == (200 if pg and vector else 503)
    assert response.json()["checks"] == {
        "postgresql": "ok" if pg else "unavailable", "qdrant": "ok" if vector else "unavailable",
    }
    assert "synthetic-private-detail" not in response.text
