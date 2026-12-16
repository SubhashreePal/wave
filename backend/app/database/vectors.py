"""Scoped vector storage. PostgreSQL determines ownership and source visibility."""
import json
from threading import RLock
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field
from qdrant_client import QdrantClient, models as q
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import EmbeddingSettings, VectorSettings
from ..providers.base import validate_vector
from ..providers.local import REVISION
from .models import Repository, Snapshot, Workspace, SourceFile, owned_snapshot

MODEL = "BAAI/bge-small-en-v1.5"
VERSION = f"bge_small_en_v1_5_onnx_q_{REVISION}_384"
COLLECTION = f"wave_code_{VERSION}"
META = {"embedding_model": MODEL, "revision": REVISION, "embedding_version": VERSION}


class Scope(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    workspace_id: UUID
    repository_id: UUID
    snapshot_id: UUID

    def authorize(self, session: Session, *, writing=False):
        snapshot = session.scalar(owned_snapshot(self.workspace_id, self.repository_id, self.snapshot_id)
                                  .execution_options(populate_existing=True))
        allowed = ("indexing", "ready") if writing else ("ready", "outdated")
        if snapshot is None or snapshot.embedding_version != VERSION or snapshot.status not in allowed:
            raise LookupError("Snapshot unavailable")
        if (snapshot.summary_json or {}).get("index"):
            raise LookupError("Managed index requires the semantic service")
        return snapshot.commit_sha

    def filter(self):
        return q.Filter(must=[
            q.FieldCondition(key=k, match=q.MatchValue(value=v))
            for k, v in (self.model_dump(mode="json") | META).items()
        ])


class Span(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    file_path: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    chunker_version: str = Field(min_length=1)

    def point_id(self, scope: Scope, content_hash: str) -> UUID:
        identity = [str(scope.snapshot_id), self.file_path, self.start_line,
                    self.end_line, content_hash, self.chunker_version]
        return uuid5(NAMESPACE_URL, json.dumps(identity, separators=(",", ":")))


def payload(session: Session, scope: Scope, span: Span, sha: str) -> dict:
    file = session.execute(select(SourceFile.content_hash, SourceFile.line_count).where(
        SourceFile.snapshot_id == scope.snapshot_id, SourceFile.path == span.file_path,
    )).one_or_none()
    if file is None or not span.start_line <= span.end_line <= file.line_count:
        raise LookupError("Invalid source range")
    return scope.model_dump(mode="json") | span.model_dump() | META | {
        "commit_sha": sha, "chunk_id": str(span.point_id(scope, file.content_hash)),
    }


class VectorStore:
    """One client per application, serialized for Qdrant Local's on-disk SQLite store."""

    collection = COLLECTION

    def __init__(self, settings: VectorSettings, embedding: EmbeddingSettings):
        if (embedding.embedding_provider, embedding.embedding_model, embedding.embedding_dimension) != (
                "fastembed", MODEL, 384):
            raise ValueError("Incompatible embedding configuration")
        self.settings = settings
        self._lock = RLock()
        self._client = None

    def _connect(self):
        if self._client is None:
            if self.settings.qdrant_mode == "local":
                self._client = QdrantClient(path=str(self.settings.qdrant_local_path))
            else:
                self._client = QdrantClient(url=self.settings.qdrant_url,
                                            api_key=self.settings.qdrant_api_key.get_secret_value(),
                                            timeout=8, check_compatibility=False)
        return self._client

    def close(self):
        with self._lock:
            if self._client is not None:
                self._client.close()
                self._client = None

    def initialize(self):
        with self._lock:
            client = self._connect()
            if not client.collection_exists(self.collection):
                client.create_collection(self.collection, vectors_config=q.VectorParams(
                    size=384, distance=q.Distance.COSINE), metadata=META)
            self.check()
            if self.settings.qdrant_mode == "cloud":
                for field in ("workspace_id", "repository_id", "snapshot_id"):
                    client.create_payload_index(self.collection, field, q.PayloadSchemaType.KEYWORD, wait=True)

    def check(self):
        with self._lock:
            info = self._connect().get_collection(self.collection)
            params = info.config.params.vectors
            if (not isinstance(params, q.VectorParams) or params.size != 384
                    or params.distance != q.Distance.COSINE or info.config.metadata != META):
                raise ValueError("Incompatible collection")
            if info.status != q.CollectionStatus.GREEN:
                raise RuntimeError("Collection unavailable")

    def put(self, session: Session, scope: Scope, span: Span, vector: list[float]):
        sha = scope.authorize(session, writing=True)
        data = payload(session, scope, span, sha)
        point = q.PointStruct(id=data["chunk_id"], vector=validate_vector(vector, 384), payload=data)
        with self._lock:
            self.check()
            self._client.upsert(self.collection, points=[point], wait=True)
        return data["chunk_id"]

    def search(self, session: Session, scope: Scope, vector: list[float], limit=5):
        if not 1 <= limit <= 100:
            raise ValueError("Invalid result limit")
        scope.authorize(session)
        with self._lock:
            self.check()
            hits = self._client.query_points(
                self.collection, query=validate_vector(vector, 384), query_filter=scope.filter(),
                limit=limit, with_payload=True, with_vectors=False,
            ).points
        sha = scope.authorize(session)
        for hit in hits:
            span = Span.model_validate({key: hit.payload[key] for key in Span.model_fields})
            expected = payload(session, scope, span, sha)
            if hit.payload != expected or str(hit.id) != expected["chunk_id"]:
                raise LookupError("Invalid vector metadata")
        return hits

    def write_chunks(self, scope: Scope, payloads: list[dict], vectors: list[list[float]]):
        """Caller holds the fenced SQL workspace lock through upsert and read-back."""
        if not 1 <= len(payloads) <= 16:
            raise ValueError("Invalid batch")
        required = scope.model_dump(mode="json") | META
        points = []
        for data, values in zip(payloads, vectors, strict=True):
            if any(data.get(k) != v for k, v in required.items()):
                raise LookupError("Scope mismatch")
            points.append(q.PointStruct(id=data["chunk_id"], payload=data, vector=validate_vector(values, 384)))
        with self._lock:
            self.check()
            self._client.upsert(self.collection, points=points, wait=True)
            rows = self._client.retrieve(self.collection, ids=[p.id for p in points],
                                         with_payload=True, with_vectors=True)
            if {str(r.id): r.payload for r in rows} != {str(p.id): p.payload for p in points}:
                raise LookupError("Incomplete vector batch")
            for row in rows:
                validate_vector(row.vector, 384)

    def count_chunks(self, scope: Scope):
        with self._lock:
            self.check()
            return self._client.count(self.collection, count_filter=scope.filter(), exact=True).count

    def verify_ids(self, scope: Scope, expected: set[UUID]):
        """A stale point can mask a missing point in a count-only check."""
        remaining = expected.copy()
        with self._lock:
            self.check()
            cursor = None
            while True:
                rows, cursor = self._client.scroll(
                    self.collection, scroll_filter=scope.filter(), offset=cursor, limit=128,
                    with_payload=False, with_vectors=False)
                for row in rows:
                    key = UUID(str(row.id))
                    if key not in remaining:
                        raise LookupError("Unexpected index point")
                    remaining.remove(key)
                if cursor is None:
                    break
                if not rows:
                    raise LookupError("Incomplete vector scan")
        if remaining:
            raise LookupError("Missing index points")

    def query_chunks(self, scope: Scope, vector, limit: int, version: str):
        filters = scope.filter()
        filters.must.append(q.FieldCondition(key="chunker_version", match=q.MatchValue(value=version)))
        with self._lock:
            self.check()
            return self._client.query_points(self.collection, query=validate_vector(vector, 384),
                                             query_filter=filters, limit=limit, with_payload=True,
                                             with_vectors=False).points

    def discard_index(self, session: Session, scope: Scope):
        """For an unpublished candidate only. Called under worker fencing."""
        row = session.scalar(owned_snapshot(scope.workspace_id, scope.repository_id, scope.snapshot_id)
                             .where(Snapshot.status == "indexing", Snapshot.embedding_version == VERSION))
        if row is None:
            raise LookupError("Index unavailable")
        with self._lock:
            self.check()
            self._client.delete(self.collection, points_selector=q.FilterSelector(filter=scope.filter()), wait=True)
            if self.count_chunks(scope):
                raise RuntimeError("Incomplete vector cleanup")

    def purge_snapshot(self, session: Session, workspace: UUID, repository: UUID, snapshot: UUID):
        # Worker only. Normal user authorization deliberately excludes tombstones.
        allowed = session.scalar(select(Snapshot.id).join(Repository, Repository.id == Snapshot.repository_id)
            .join(Workspace, Workspace.id == Repository.workspace_id).where(
                Workspace.id == workspace, Repository.id == repository, Snapshot.workspace_id == workspace,
                Snapshot.id == snapshot, Workspace.deleted_at.is_not(None) | Repository.deleted_at.is_not(None)))
        if not allowed:
            raise LookupError("Cleanup scope unavailable")
        scope = Scope(workspace_id=workspace, repository_id=repository, snapshot_id=snapshot)
        with self._lock:
            self.check()
            self._client.delete(self.collection, points_selector=q.FilterSelector(filter=scope.filter()), wait=True)

    def delete_snapshot(self, session: Session, scope: Scope):
        scope.authorize(session)
        with self._lock:
            self.check()
            self._client.delete(self.collection, points_selector=q.FilterSelector(filter=scope.filter()), wait=True)
