import logging
from threading import Lock

from sqlalchemy import text

from ..core.config import EmbeddingSettings, PostgresSettings, VectorSettings
from .postgres import engine_for, transaction


log = logging.getLogger(__name__)


class Storage:
    def __init__(self):
        self._lock = Lock()
        self._engine = None
        self._vectors = None
        self._encoder = None

    @property
    def encoder(self):
        with self._lock:
            if self._encoder is None:
                from ..providers.local import FastEmbedProvider

                self._encoder = FastEmbedProvider(EmbeddingSettings())
            return self._encoder

    @property
    def engine(self):
        with self._lock:
            if self._engine is None:
                self._engine = engine_for(PostgresSettings())
            return self._engine

    @property
    def vectors(self):
        with self._lock:
            if self._vectors is None:
                from .vectors import VectorStore

                self._vectors = VectorStore(VectorSettings(), EmbeddingSettings())
            return self._vectors

    def check_postgres(self):
        with transaction(self.engine) as session:
            if session.scalar(text("SELECT 1")) != 1 or session.scalar(
                text("SELECT version_num FROM alembic_version")
            ) != "0008":
                log.error("PostgreSQL schema mismatch. Expected 0008. Check Alembic and restart WAVE.")
                raise RuntimeError("Schema unavailable")
            session.execute(text("SELECT w.id, r.id, s.tree_sha, f.blob_sha, j.id, k.key, u.count, c.start_offset "
                                 "FROM workspaces w, repositories r, snapshots s, source_files f, "
                                 "jobs j, idempotency_keys k, ingestion_usage u, code_chunks c, conversations, messages, reviews, findings, patches, checkpoints, generated_tests, roadmaps, ai_usage LIMIT 0"))

    def readiness(self):
        checks = {}
        for name, probe in (("postgresql", self.check_postgres), ("qdrant", lambda: self.vectors.check())):
            try:
                probe()
                checks[name] = "ok"
            except Exception as exc:
                log.warning("Readiness failed for %s (%s)", name, type(exc).__name__)
                checks[name] = "unavailable"
        return checks

    def close(self):
        with self._lock:
            if self._vectors is not None:
                self._vectors.close()
                self._vectors = None
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None


if __name__ == "__main__":
    storage = Storage()
    try:
        storage.vectors.initialize()
        print("Qdrant collection verified", storage.vectors.collection)
    except Exception as exc:
        raise SystemExit(f"Qdrant initialization failed ({type(exc).__name__}). Check configuration and lock.") from None
    finally:
        storage.close()
