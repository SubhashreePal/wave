"""The API holds the authenticated workspace row lock throughout these operations."""
import hashlib
from datetime import timedelta
from uuid import UUID

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from ..core.config import Settings
from ..core.errors import ApiError
from ..database.models import IdempotencyKey, IngestionUsage, Job, Repository, Snapshot
from . import jobs
from .github import GitHubError, normalize_url


def owned(db: Session, workspace: UUID, repository: UUID):
    return jobs.require(db.scalar(select(Repository).where(
        Repository.id == repository, Repository.workspace_id == workspace, Repository.deleted_at.is_(None))))


def reserve(db: Session, workspace: UUID, settings: Settings):
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(8735401)"))
    hour = jobs.utcnow().replace(minute=0, second=0, microsecond=0)
    for scope, limit in (("global", settings.ingestion_global_per_hour),
                         (str(workspace), settings.ingestion_workspace_per_hour)):
        row = db.get(IngestionUsage, scope)
        if row is None:
            row = IngestionUsage(scope=scope, bucket=hour, count=0)
            db.add(row)
        elif jobs.as_utc(row.bucket) < hour:
            row.bucket, row.count = hour, 0
        if row.count >= limit:
            raise ApiError("QUOTA_EXHAUSTED")
        row.count += 1


def digest(value: str):
    return hashlib.sha256(value.encode()).hexdigest()


def submit(db: Session, workspace: UUID, settings: Settings, key: str | None, *,
           url: str | None = None, repository: UUID | None = None, granted: bool = False):
    if settings.production and not granted:
        raise ApiError("LIVE_ACCESS_REQUIRED")
    route = f"repositories/{repository}/reindex" if repository else "repositories"
    if repository:
        repo = owned(db, workspace, repository)
        body = digest("")
    else:
        try:
            owner, name = normalize_url(url or "")
        except GitHubError:
            raise ApiError("INVALID_GITHUB_URL") from None
        body = digest(f"{owner}/{name}")
        repo = db.scalar(select(Repository).where(
            Repository.workspace_id == workspace, Repository.owner == owner,
            Repository.name == name, Repository.deleted_at.is_(None)))
    now = jobs.utcnow()
    if key:
        cached = db.get(IdempotencyKey, (workspace, route, digest(key)))
        if cached and jobs.as_utc(cached.expires_at) > now:
            if cached.body_digest != body:
                raise ApiError("IDEMPOTENCY_CONFLICT")
            owned(db, workspace, cached.repository_id)
            return cached.result_json
        db.execute(delete(IdempotencyKey).where(
            IdempotencyKey.workspace_id == workspace, IdempotencyKey.expires_at <= now))

    active = db.scalar(select(Job).where(Job.workspace_id == workspace, Job.status.in_(jobs.ACTIVE)))
    existing = None
    if repo and not repository:
        existing = db.scalar(select(Job).join(Snapshot, Snapshot.id == Job.snapshot_id).where(
            Job.workspace_id == workspace, Snapshot.repository_id == repo.id, Job.type.in_(("ingest", "index")),
            Job.status.in_((*jobs.ACTIVE, "succeeded"))).order_by(Job.created_at.desc()).limit(1))
    if existing:
        job = existing
    else:
        if active:
            raise ApiError("JOB_ALREADY_ACTIVE")
        reserve(db, workspace, settings)
        if not repo:
            repo = Repository(workspace_id=workspace, owner=owner, name=name)
            db.add(repo)
            db.flush()
        snapshot = Snapshot(workspace_id=workspace, repository_id=repo.id, embedding_version="source_only")
        db.add(snapshot)
        db.flush()
        job = jobs.create_job(db, workspace, "ingest", snapshot.id,
                              inputs={"production_grant": True} if settings.production else {})
        job.stage = "queued"
    result = {"repository_id": str(repo.id), "snapshot_id": str(job.snapshot_id),
              "job_id": str(job.id), "status": job.status}
    if key:
        # Bound duplicate aliases even when they do not consume an ingestion slot.
        if db.scalar(select(func.count()).select_from(IdempotencyKey).where(
                IdempotencyKey.workspace_id == workspace)) >= 24 * settings.ingestion_workspace_per_hour * 2:
            raise ApiError("QUOTA_EXHAUSTED")
        db.add(IdempotencyKey(workspace_id=workspace, route=route, key=digest(key),
                              body_digest=body, result_json=result, repository_id=repo.id,
                              expires_at=now + timedelta(hours=24)))
    return result


def remove(db: Session, workspace: UUID, repository: UUID):
    repo = owned(db, workspace, repository)
    active = db.scalar(select(Job).where(Job.workspace_id == workspace, Job.status.in_(jobs.ACTIVE)))
    if active:
        if not active.snapshot_id or not db.scalar(select(Snapshot.id).where(
                Snapshot.id == active.snapshot_id, Snapshot.repository_id == repo.id)):
            raise ApiError("JOB_ALREADY_ACTIVE")
        active.status, active.stage = "failed", "revoked"
        active.lease_owner = active.lease_until = None
    repo.active_snapshot_id = None
    repo.deleted_at = jobs.utcnow()
    db.flush()
    return jobs.create_job(db, workspace, "repo_cleanup", inputs={"repository_id": str(repo.id)})
