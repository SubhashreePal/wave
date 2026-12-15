"""Internal transactional operations. Shared by the API and leased worker."""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..database.models import Job, Repository, Snapshot, Workspace

ACTIVE = ("queued", "running")
TERMINAL = ("succeeded", "partial", "failed")


def utcnow():
    return datetime.now(timezone.utc)


def as_utc(value: datetime):
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def require(row):
    if row is None:
        raise ApiError("RESOURCE_NOT_FOUND")
    return row


def lock_workspace(db: Session, workspace_id: UUID):
    row = require(db.scalar(select(Workspace).where(
        Workspace.id == workspace_id, Workspace.deleted_at.is_(None)
    ).with_for_update().execution_options(populate_existing=True)))
    if as_utc(row.expires_at) <= utcnow():
        raise ApiError("SESSION_EXPIRED")
    return row


def snapshots(workspace_id: UUID):
    return select(Snapshot).join(Repository, Repository.id == Snapshot.repository_id).where(
        Repository.workspace_id == workspace_id, Snapshot.workspace_id == workspace_id,
        Repository.deleted_at.is_(None))


def job_query(workspace_id: UUID, job_id: UUID):
    visible = snapshots(workspace_id).with_only_columns(Snapshot.id)
    return select(Job).where(Job.workspace_id == workspace_id, Job.id == job_id,
                             or_(Job.snapshot_id.is_(None), Job.snapshot_id.in_(visible)))


def create_job(db: Session, workspace_id: UUID, kind: str, snapshot_id: UUID | None = None,
               *, inputs: dict | None = None) -> Job:
    lock_workspace(db, workspace_id)
    if snapshot_id is not None:
        require(db.scalar(snapshots(workspace_id).where(Snapshot.id == snapshot_id)))
    if db.scalar(select(Job.id).where(Job.workspace_id == workspace_id, Job.status.in_(ACTIVE))):
        raise ApiError("JOB_ALREADY_ACTIVE")
    job = Job(workspace_id=workspace_id, type=kind, snapshot_id=snapshot_id,
              input_json=inputs or {}, status="queued")
    db.add(job)
    db.flush()
    return job


def transition(db: Session, workspace_id: UUID, job_id: UUID, expected: str, target: str,
               *, lease: str | None = None, stage: str | None = None,
               result: dict | None = None, error: dict | None = None) -> Job:
    """Lock workspace first, then reject stale transitions or an old worker lease."""
    lock_workspace(db, workspace_id)
    job = require(db.scalar(job_query(workspace_id, job_id).with_for_update()
                            .execution_options(populate_existing=True)))
    now = utcnow()
    if job.status != expected:
        raise ValueError("Stale job state")
    if expected == "queued" and target == "running":
        job.lease_owner = str(uuid4())
        job.lease_until = now + timedelta(minutes=1)
        job.attempts += 1
    elif expected == "running" and target in (*TERMINAL, "queued"):
        if not lease or job.lease_owner != lease or not job.lease_until or as_utc(job.lease_until) <= now:
            raise ValueError("Invalid job lease")
        job.lease_owner = job.lease_until = None
    else:
        raise ValueError("Invalid job transition")
    job.status, job.stage = target, stage
    job.result_json, job.error_json = result, error
    db.flush()
    return job
