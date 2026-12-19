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
    live_until: Mapped[datetime | None]
    last_review_at: Mapped[datetime | None]
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(index=True)
    deleted_at: Mapped[datetime | None]


class AIUsage(Base):
    """UTC counters survive workspace deletion. Subjects contain no session identifiers."""
    __tablename__ = "ai_usage"
    day: Mapped[str] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(primary_key=True)
    requests: Mapped[int]
    tokens: Mapped[int]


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
        UniqueConstraint("snapshot_id", "id", name="uq_source_snapshot_id"),
        CheckConstraint("line_count >= 0", name="nonnegative_lines"),
    )


class CodeChunk(Base):
    """Source, snapshot and repository own immutable file and commit metadata."""
    __tablename__ = "code_chunks"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    snapshot_id: Mapped[UUID]
    source_file_id: Mapped[UUID]
    symbol: Mapped[str | None]
    symbol_type: Mapped[str | None]
    start_line: Mapped[int]
    end_line: Mapped[int]
    start_offset: Mapped[int]
    end_offset: Mapped[int]
    content_hash: Mapped[str]
    chunker_version: Mapped[str]
    token_count: Mapped[int]
    __table_args__ = (
        ForeignKeyConstraint(["snapshot_id", "source_file_id"], ["source_files.snapshot_id", "source_files.id"],
                             ondelete="CASCADE", name="fk_chunk_source"),
        UniqueConstraint("snapshot_id", "source_file_id", "start_offset", name="uq_chunk_start"),
        CheckConstraint("start_line >= 1 AND end_line >= start_line AND start_offset >= 0 "
                        "AND end_offset > start_offset AND token_count BETWEEN 1 AND 512", name="chunk_bounds"),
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
        UniqueConstraint("id", "snapshot_id", name="uq_job_snapshot"),
        CheckConstraint("attempts >= 0", name="nonnegative_attempts"),
        Index("ix_job_schedule", "status", "next_attempt_at"),
        Index("uq_active_job", "workspace_id", unique=True,
              postgresql_where=text("status IN ('queued','running')")),
    )


class Review(Record, Base):
    __tablename__ = "reviews"
    job_id: Mapped[UUID] = mapped_column(unique=True)
    snapshot_id: Mapped[UUID] = mapped_column(index=True)
    commit_sha: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="queued")
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    coverage_json: Mapped[dict] = mapped_column(default=dict)
    warnings_json: Mapped[dict] = mapped_column(default=dict)
    execution_json: Mapped[dict] = mapped_column(default=dict)
    summary_json: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (
        ForeignKeyConstraint(["job_id", "snapshot_id"], ["jobs.id", "jobs.snapshot_id"], name="fk_review_job"),
        UniqueConstraint("id", "snapshot_id", name="uq_review_snapshot"),
        CheckConstraint("status IN ('queued','running','succeeded','partial','failed')", name="review_status"),
    )


class ReviewFinding(Record, Base):
    __tablename__ = "findings"
    review_id: Mapped[UUID]
    snapshot_id: Mapped[UUID]
    source_file_id: Mapped[UUID] = mapped_column(index=True)
    dedup_key: Mapped[str]
    priority: Mapped[int]
    category: Mapped[str]
    severity: Mapped[str]
    confidence: Mapped[str]
    verification_status: Mapped[str]
    start_line: Mapped[int]
    end_line: Mapped[int]
    evidence: Mapped[str]
    title: Mapped[str]
    explanation: Mapped[str]
    impact: Mapped[str | None]
    recommendation: Mapped[str]
    provenance_json: Mapped[dict]
    __table_args__ = (
        ForeignKeyConstraint(["review_id", "snapshot_id"], ["reviews.id", "reviews.snapshot_id"],
                             name="fk_finding_review", ondelete="CASCADE"),
        ForeignKeyConstraint(["snapshot_id", "source_file_id"], ["source_files.snapshot_id", "source_files.id"],
                             name="fk_finding_source"),
        UniqueConstraint("id", "snapshot_id", name="uq_finding_snapshot"),
        UniqueConstraint("review_id", "dedup_key", name="uq_review_dedup"),
        UniqueConstraint("review_id", "priority", name="uq_review_priority"),
        CheckConstraint("start_line >= 1 AND end_line >= start_line", name="finding_lines"),
    )


class Conversation(Record, Base):
    __tablename__ = "conversations"
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"), index=True)


class Message(Record, Base):
    __tablename__ = "messages"
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"))
    position: Mapped[int]
    role: Mapped[str]
    content: Mapped[str]
    citations_json: Mapped[dict] = mapped_column(default=dict)
    grounding_status: Mapped[str | None]
    __table_args__ = (UniqueConstraint("conversation_id", "position", name="uq_message_position"),)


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


class Patch(Record, Base):
    __tablename__ = "patches"
    job_id: Mapped[UUID] = mapped_column(unique=True)
    finding_id: Mapped[UUID] = mapped_column(index=True)
    snapshot_id: Mapped[UUID] = mapped_column(index=True)
    commit_sha: Mapped[str]
    source_hash: Mapped[str]
    blob_sha: Mapped[str]
    graph_thread_id: Mapped[str] = mapped_column(unique=True, default=lambda: str(uuid4()))
    applicability_status: Mapped[str] = mapped_column(default="generating")
    approval_status: Mapped[str] = mapped_column(default="unavailable")
    diff: Mapped[str | None]
    digest: Mapped[str | None]
    approved_digest: Mapped[str | None]
    explanation: Mapped[str | None]
    details: Mapped[dict] = mapped_column(default=dict)
    validation: Mapped[dict] = mapped_column(default=dict)
    validated_at: Mapped[datetime | None]
    decided_at: Mapped[datetime | None]
    __table_args__ = (
        ForeignKeyConstraint(["finding_id", "snapshot_id"], ["findings.id", "findings.snapshot_id"],
                             name="fk_patch_finding"),
        ForeignKeyConstraint(["job_id", "snapshot_id"], ["jobs.id", "jobs.snapshot_id"], name="fk_patch_job"),
        CheckConstraint("approval_status IN ('unavailable','pending','approved','rejected')", name="patch_decision"),
        CheckConstraint("approval_status != 'approved' OR (approved_digest IS NOT NULL AND "
                        "digest IS NOT NULL AND approved_digest = digest AND decided_at IS NOT NULL "
                        "AND applicability_status = 'valid')", name="approved_digest_match"),
    )


class Artifact(Record):
    job_id: Mapped[UUID] = mapped_column(unique=True)
    snapshot_id: Mapped[UUID] = mapped_column(index=True)
    commit_sha: Mapped[str]
    status: Mapped[str] = mapped_column(default="queued")
    warnings_json: Mapped[dict] = mapped_column(default=dict)
    tokens: Mapped[int | None]


class GeneratedTest(Artifact, Base):
    __tablename__ = "generated_tests"
    source_file_id: Mapped[UUID]
    source_hash: Mapped[str]
    blob_sha: Mapped[str]
    file_path: Mapped[str]
    symbol: Mapped[str]
    start_line: Mapped[int]
    end_line: Mapped[int]
    code: Mapped[str | None]
    syntax_status: Mapped[str] = mapped_column(default="unchecked")
    execution_status: Mapped[str] = mapped_column(default="not_run")
    assumptions_json: Mapped[dict] = mapped_column(default=dict)
    validation_json: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (
        ForeignKeyConstraint(["job_id", "snapshot_id"], ["jobs.id", "jobs.snapshot_id"], name="fk_test_job"),
        ForeignKeyConstraint(["snapshot_id", "source_file_id"], ["source_files.snapshot_id", "source_files.id"],
                             name="fk_test_source"),
        CheckConstraint("execution_status = 'not_run'", name="no_test_execution"),
    )


class Roadmap(Artifact, Base):
    __tablename__ = "roadmaps"
    review_id: Mapped[UUID] = mapped_column(index=True)
    partial_review: Mapped[bool]
    topics_json: Mapped[dict] = mapped_column(default=dict)
    __table_args__ = (
        ForeignKeyConstraint(["job_id", "snapshot_id"], ["jobs.id", "jobs.snapshot_id"], name="fk_roadmap_job"),
        ForeignKeyConstraint(["review_id", "snapshot_id"], ["reviews.id", "reviews.snapshot_id"],
                             name="fk_roadmap_review"),
    )
