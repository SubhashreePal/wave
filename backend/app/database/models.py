from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index,
    UniqueConstraint, func, select, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict: JSONB}


class Record:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Workspace(Record, Base):
    __tablename__ = "workspaces"
    session_hash: Mapped[str] = mapped_column(unique=True)
    live_enabled: Mapped[bool] = mapped_column(server_default=text("false"))
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(index=True)
    deleted_at: Mapped[datetime | None]


class Repository(Record, Base):
    __tablename__ = "repositories"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    owner: Mapped[str]
    name: Mapped[str]
    active_snapshot_id: Mapped[UUID | None] = mapped_column(index=True)
    deleted_at: Mapped[datetime | None]
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        Index("uq_live_repository", "workspace_id", text("lower(owner)"),
              text("lower(name)"), unique=True, postgresql_where=text("deleted_at IS NULL")),
        ForeignKeyConstraint(["id", "active_snapshot_id"], ["snapshots.repository_id", "snapshots.id"],
                             name="fk_active_snapshot", use_alter=True),
    )


class Snapshot(Record, Base):
    __tablename__ = "snapshots"
    workspace_id: Mapped[UUID]
    repository_id: Mapped[UUID] = mapped_column(index=True)
    branch: Mapped[str | None]
    tree_sha: Mapped[str | None]
    commit_sha: Mapped[str | None] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(server_default="queued")
    coverage_json: Mapped[dict | None]
    summary_json: Mapped[dict | None]
    embedding_version: Mapped[str]
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "repository_id"], ["repositories.workspace_id", "repositories.id"]),
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("repository_id", "id"),
        CheckConstraint("status IN ('queued','ingesting','ingested','indexing','ready','outdated','failed')", name="snapshot_status"),
    )


class SourceFile(Record, Base):
    __tablename__ = "source_files"
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("snapshots.id"))
    path: Mapped[str]
    language: Mapped[str]
    sanitized_text: Mapped[str]
    content_hash: Mapped[str]
    line_count: Mapped[int]
    blob_sha: Mapped[str | None]
    sanitized: Mapped[bool | None]
    modified: Mapped[bool | None]
    parse_status: Mapped[str]
    __table_args__ = (
        UniqueConstraint("snapshot_id", "path"),
        CheckConstraint("line_count >= 0", name="nonnegative_lines"),
    )


class Job(Record, Base):
    __tablename__ = "jobs"
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"), index=True)
    snapshot_id: Mapped[UUID | None] = mapped_column(index=True)
    type: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="queued")
    stage: Mapped[str | None]
    input_json: Mapped[dict] = mapped_column(default=dict)
    result_json: Mapped[dict | None]
    error_json: Mapped[dict | None]
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    lease_owner: Mapped[str | None]
    lease_until: Mapped[datetime | None] = mapped_column(index=True)
    next_attempt_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "snapshot_id"], ["snapshots.workspace_id", "snapshots.id"]),
        CheckConstraint("status IN ('queued','running','succeeded','partial','failed')", name="job_status"),
        CheckConstraint("attempts >= 0", name="nonnegative_attempts"),
        Index("ix_job_schedule", "status", "next_attempt_at"),
        Index("uq_active_job", "workspace_id", unique=True,
              postgresql_where=text("status IN ('queued','running')")),
    )


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    workspace_id: Mapped[UUID] = mapped_column(primary_key=True)
    route: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    repository_id: Mapped[UUID]
    body_digest: Mapped[str]
    result_json: Mapped[dict]
    expires_at: Mapped[datetime]
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "repository_id"], ["repositories.workspace_id", "repositories.id"]),
    )


class IngestionUsage(Base):
    __tablename__ = "ingestion_usage"
    scope: Mapped[str] = mapped_column(primary_key=True)
    bucket: Mapped[datetime]
    count: Mapped[int]


def owned_snapshot(workspace_id: UUID, repository_id: UUID, snapshot_id: UUID):
    return (select(Snapshot)
            .join(Repository, Repository.id == Snapshot.repository_id)
            .join(Workspace, Workspace.id == Repository.workspace_id)
            .where(Workspace.id == workspace_id, Workspace.deleted_at.is_(None),
                   Workspace.expires_at > func.clock_timestamp(), Repository.id == repository_id,
                   Repository.deleted_at.is_(None), Snapshot.id == snapshot_id))
