"""Read one immutable source snapshot under the caller's authenticated workspace."""
import hashlib
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..database.models import Snapshot, SourceFile, Workspace, owned_snapshot
from .github import SHA
from .jobs import utcnow
from .sessions import IDLE
from .source_policy import source_lines


@dataclass(frozen=True)
class StoredSource:
    workspace_id: UUID
    repository_id: UUID
    snapshot_id: UUID
    source_file_id: UUID
    commit_sha: str
    path: str
    language: str
    blob_sha: str
    content_hash: str
    sanitized: bool
    modified: bool
    line_count: int
    content: str = field(repr=False)


def blob_hash(raw: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()


def read_sources(db: Session, workspace_id: UUID, repository_id: UUID,
                 snapshot_id: UUID, *, indexing=False) -> tuple[StoredSource, ...]:
    """Use server-resolved workspace identity. Release the transaction before parsing."""
    query = owned_snapshot(workspace_id, repository_id, snapshot_id).where(
        Workspace.last_seen_at > utcnow() - IDLE).execution_options(populate_existing=True)
    snapshot = db.scalar(query)
    if snapshot is None:
        raise ApiError("RESOURCE_NOT_FOUND")
    coverage = snapshot.coverage_json or {}
    allowed = ("indexing",) if indexing else ("ingested", "ready", "outdated")
    if (snapshot.status not in allowed
            or not SHA.fullmatch(snapshot.commit_sha or "") or not SHA.fullmatch(snapshot.tree_sha or "")
            or coverage.get("tree_complete") is not True or coverage.get("failed") != 0):
        raise ApiError("SNAPSHOT_NOT_READY")

    rows = db.scalars(select(SourceFile).where(
        SourceFile.snapshot_id.in_(query.with_only_columns(Snapshot.id))
    ).order_by(SourceFile.path).execution_options(populate_existing=True))
    sources = []
    size = 0
    for row in rows:
        content = row.sanitized_text.encode()
        # Day 2's only transformation is removal of a UTF-8 BOM.
        raw = (b"\xef\xbb\xbf" if row.modified else b"") + content
        blob = blob_hash(raw)
        size += len(raw)
        if (not row.sanitized or row.modified is None or blob != row.blob_sha
                or hashlib.sha256(content).hexdigest() != row.content_hash
                or source_lines(row.sanitized_text) != row.line_count
                or len(raw) > 102400 or size > 2097152 or len(sources) >= 150):
            raise ApiError("SNAPSHOT_NOT_READY")
        sources.append(StoredSource(workspace_id, repository_id, snapshot_id, row.id,
                                    snapshot.commit_sha, row.path, row.language, blob,
                                    row.content_hash, row.sanitized, row.modified,
                                    row.line_count, row.sanitized_text))
    if (not sources or len(sources) != coverage.get("included") or size != coverage.get("included_bytes")
            or sum(f.line_count for f in sources) != coverage.get("lines")):
        raise ApiError("SNAPSHOT_NOT_READY")
    return tuple(sources)
