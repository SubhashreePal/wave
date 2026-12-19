"""Short transactions for claiming, fencing, publishing and purging source snapshots."""
import random
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.orm import Session

from ..database.models import (
    CodeChunk,
    Conversation,
    IdempotencyKey,
    IngestionUsage,
    Job,
    Message,
    Repository,
    Review,
    ReviewFinding,
    Snapshot,
    SourceFile,
    Workspace,
)
from . import jobs, sessions
from .github import GitHubError
from .retrieval import Retrieval

TYPES = ("ingest", "index", "chat", "review", "fix", "tests", "roadmap", "repo_cleanup", "cleanup")
MESSAGES = {
    "REPOSITORY_INACCESSIBLE": "Public repository unavailable.",
    "UNSUPPORTED_LANGUAGE": "No usable Python source.",
    "REPOSITORY_TOO_LARGE": "Repository exceeds ingestion limits.",
    "RATE_LIMITED": "Request rate limit reached.",
    "UPSTREAM_INVALID_RESPONSE": "GitHub data could not be verified.",
    "PROVIDER_UNAVAILABLE": "Provider unavailable.",
    "QUOTA_EXHAUSTED": "Provider budget exhausted.",
    "LIVE_ACCESS_REQUIRED": "Live AI disabled.",
    "STORAGE_UNAVAILABLE": "Storage unavailable.",
    "INTERNAL_ERROR": "Repository processing failed.",
    "VALIDATION_ERROR": "Artifact validation failed.",
    "REVIEW_FAILED": "Repository review failed.",
    "INDEX_FAILED": "Local semantic indexing failed.",
}


class LostLease(Exception):
    pass


@dataclass(frozen=True)
class Claim:
    workspace: UUID
    job: UUID
    token: str
    kind: str
    url: str | None = None
    pinned: tuple[str, str, str] | None = None
    discard: bool = False


def now(db):
    if db.get_bind().dialect.name == "postgresql":
        return db.scalar(select(func.clock_timestamp()))
    return jobs.utcnow()


def expire(db: Session, scope=None):
    cutoff = now(db)
    query = select(Workspace).where(Workspace.deleted_at.is_(None), or_(
        Workspace.expires_at <= cutoff, Workspace.last_seen_at <= cutoff - sessions.IDLE))
    if scope is not None:
        query = query.where(Workspace.id.in_(scope))
    for workspace in db.scalars(query.order_by(Workspace.expires_at).limit(10).with_for_update(skip_locked=True)):
        sessions.revoke(db, workspace)


def claim(db: Session, settings, retries: int, scope=None, access=None) -> Claim | None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(8735402)"))
    current = now(db)
    running = db.scalar(select(func.count()).select_from(Job).where(
        Job.type.in_(TYPES), Job.status == "running", Job.lease_until > current))
    if running >= settings.worker_concurrency:
        return None
    query = select(Job, Workspace).join(Workspace, Job.workspace_id == Workspace.id).where(
        Job.type.in_(TYPES),
        or_((Job.status == "queued") & or_(Job.next_attempt_at.is_(None), Job.next_attempt_at <= current),
            (Job.status == "running") & or_(Job.lease_until.is_(None), Job.lease_until <= current)),
        or_((Job.type == "cleanup") & Workspace.deleted_at.is_not(None),
            ((Job.type != "cleanup") & Workspace.deleted_at.is_(None) & (Workspace.expires_at > current)
             & (Workspace.last_seen_at > current - sessions.IDLE))))
    if running >= settings.max_global_ai_jobs:
        active_ai = db.scalar(select(func.count()).select_from(Job).where(
            Job.type.in_(("chat", "review", "fix", "tests", "roadmap")), Job.status == "running", Job.lease_until > current))
        if active_ai >= settings.max_global_ai_jobs:
            query = query.where(Job.type.not_in(("chat", "review", "fix", "tests", "roadmap")))
    if scope is not None:
        query = query.where(Job.workspace_id.in_(scope))
    pair = db.execute(query.order_by(Job.created_at).limit(1).with_for_update(skip_locked=True)).first()
    if not pair:
        return None
    job, workspace = pair
    url = pinned = None
    if job.type in ("ingest", "index"):
        states = ("queued", "ingesting") if job.type == "ingest" else ("indexing",)
        snapshot = db.scalar(jobs.snapshots(workspace.id).where(
            Snapshot.id == job.snapshot_id, Snapshot.status.in_(states)))
        if snapshot is None:
            # A malformed oldest row must not roll back every subsequent poll.
            job.status, job.stage = "failed", "invalid_target"
            job.lease_owner = job.lease_until = None
            job.error_json = error("INTERNAL_ERROR", False, {"reason": "invalid_target"})
            return None
        if settings.production and job.type == "ingest" and not (
            access and access.allowed(workspace) and (job.input_json or {}).get("production_grant")
        ):
            snapshot.status = job.status = "failed"
            job.stage = "authorization_expired"
            job.error_json = error("LIVE_ACCESS_REQUIRED", False, {})
            job.lease_owner = job.lease_until = None
            return None
    if job.type == "ingest":
        if job.attempts >= retries + 1:
            snapshot.status = job.status = "failed"
            job.stage = "interrupted"
            job.error_json = error("STORAGE_UNAVAILABLE", False, {"reason": "lease_expired"})
            job.lease_owner = job.lease_until = None
            return None
        snapshot.status = "ingesting"
        repo = db.get(Repository, snapshot.repository_id)
        url = f"https://github.com/{repo.owner}/{repo.name}"
        if snapshot.commit_sha:
            pinned = snapshot.branch, snapshot.commit_sha, snapshot.tree_sha
    if job.type in ("tests", "roadmap") and job.attempts:
        from . import artifacts
        artifacts.fail(db, job, "PROVIDER_UNAVAILABLE")
        return None
    if job.type == "fix" and job.attempts:
        # The previous worker may already have incurred provider usage.
        from . import patches
        patches.failed(db, job, "PROVIDER_UNAVAILABLE")
        return None
    if job.type == "review":
        from . import review_jobs
        if not review_jobs.claim(db, job, current, retries):
            return None
    if job.type == "chat" and job.attempts:
        # An interrupted external generation may already have been charged.
        job.status, job.stage = "failed", "interrupted"
        job.lease_owner = job.lease_until = None
        job.error_json = error("PROVIDER_UNAVAILABLE", False, {"reason": "lease_expired"})
        return None
    if job.type == "index" and job.attempts >= retries + 1 and not job.input_json.get("discard"):
        job.input_json = {"discard": error("INDEX_FAILED", False, {"reason": "lease_expired"})}
    discard = bool(job.input_json.get("discard")) and job.type == "index"
    job.attempts += 1
    job.lease_owner = str(uuid4())
    job.lease_until = current + timedelta(seconds=settings.worker_lease_seconds)
    job.status = "running"
    job.stage = "fetching_metadata" if url else "cleaning"
    if job.type in ("fix", "tests", "roadmap"):
        job.stage = "generating"
    if job.type == "review":
        job.stage = "validating_snapshot"
    if job.type == "chat":
        job.stage = "retrieving"
    if job.type == "index":
        job.stage = "discarding" if discard else "analyzing"
    job.next_attempt_at = job.error_json = None
    if not discard:
        job.result_json = None
    return Claim(workspace.id, job.id, job.lease_owner, job.type, url, pinned, discard)


def fence(db, ticket):
    workspace = db.scalar(select(Workspace).where(Workspace.id == ticket.workspace).with_for_update())
    job = db.scalar(select(Job).where(Job.id == ticket.job, Job.workspace_id == ticket.workspace,
                    Job.type == ticket.kind, Job.status == "running", Job.lease_owner == ticket.token)
                    .with_for_update())
    current = now(db)
    if not workspace or not job or not job.lease_until or jobs.as_utc(job.lease_until) <= current:
        raise LostLease
    if ticket.kind == "cleanup":
        if not workspace.deleted_at:
            raise LostLease
    elif (workspace.deleted_at or jobs.as_utc(workspace.expires_at) <= current or
          jobs.as_utc(workspace.last_seen_at) + sessions.IDLE <= current):
        raise LostLease
    return job


def target(db, job):
    snapshot = db.scalar(jobs.snapshots(job.workspace_id).where(
        Snapshot.id == job.snapshot_id, Snapshot.status == "ingesting"))
    if not snapshot:
        raise LostLease
    return snapshot


def renew(db, ticket, seconds):
    job = fence(db, ticket)
    job.lease_until = now(db) + timedelta(seconds=seconds)


def progress(completed, total):
    return {"progress": {"completed": completed, "total": total, "unit": "files"}}


def report(db, ticket, stage, pin=None, completed=None, total=None):
    job = fence(db, ticket)
    snapshot = target(db, job)
    if pin:
        if snapshot.commit_sha and pin != (snapshot.branch, snapshot.commit_sha, snapshot.tree_sha):
            raise LostLease
        snapshot.branch, snapshot.commit_sha, snapshot.tree_sha = pin
    job.stage = stage
    job.result_json = progress(completed, total) if completed is not None else None


def finish(job, result):
    job.status, job.stage = "succeeded", "completed"
    job.result_json = result
    job.lease_owner = job.lease_until = None


def persist(db, ticket, data: Retrieval, *, index_sources=False):
    job = fence(db, ticket)
    snapshot = target(db, job)
    repo = db.get(Repository, snapshot.repository_id)
    m = data.metadata
    if ((repo.owner, repo.name) != (m.owner.lower(), m.name.lower()) or
            (snapshot.branch, snapshot.commit_sha, snapshot.tree_sha) !=
            (m.default_branch, m.commit_sha, m.tree_sha) or any(not f.sanitized for f in data.files)):
        raise GitHubError("UPSTREAM_INVALID_RESPONSE")
    if not any(f.language == "Python" for f in data.files):
        raise GitHubError("UNSUPPORTED_LANGUAGE")
    db.add_all([SourceFile(snapshot_id=snapshot.id, path=f.path, language=f.language or "Text",
                           sanitized_text=f.content, blob_sha=f.blob_sha, content_hash=f.content_hash,
                           line_count=f.line_count, sanitized=f.sanitized, modified=f.modified,
                           parse_status="unparsed") for f in data.files])
    db.flush()
    fence(db, ticket)
    snapshot.coverage_json = data.coverage.model_dump() | {
        "warnings": data.warnings, "indexed": 0, "skipped": data.coverage.excluded, "failed": 0,
        "languages": dict(Counter(f.language or "Text" for f in data.files))}
    snapshot.status = "ingested"
    if index_sources:
        from .semantic import schedule
        schedule(job, snapshot)
        return
    repo.active_snapshot_id = snapshot.id
    count = len(data.files)
    finish(job, progress(count, count) | {"type": "snapshot", "id": str(snapshot.id)})


def error(code, retry, details):
    return {"code": code, "message": MESSAGES[code], "request_id": str(uuid4()),
            "retryable": retry, "details": details}


def fail(db, ticket, code, retries, retry_after=None):
    job = fence(db, ticket)
    reason = code if code in ("GITHUB_TIMEOUT", "GITHUB_PERMISSION_DENIED", "REQUEST_BUDGET_EXHAUSTED",
                              "BLOB_INTEGRITY_FAILED", "UNSAFE_TREE_PATH", "REDIRECT_REJECTED") else None
    code = {"GITHUB_TIMEOUT": "PROVIDER_UNAVAILABLE", "GITHUB_PERMISSION_DENIED": "REPOSITORY_INACCESSIBLE",
            "REQUEST_BUDGET_EXHAUSTED": "REPOSITORY_TOO_LARGE"}.get(code, code)
    if code not in MESSAGES:
        code = "UPSTREAM_INVALID_RESPONSE"
    retry = ticket.kind != "ingest" or (job.attempts <= retries and code in (
        "PROVIDER_UNAVAILABLE", "STORAGE_UNAVAILABLE"))
    details = {"reason": reason} if reason else {}
    if retry_after:
        details["retry_after"] = retry_after
    job.error_json = error(code, retry, details)
    job.lease_owner = job.lease_until = None
    if retry:
        delay = max(retry_after or 0, 2 ** min(job.attempts, 8) + random.random())
        job.next_attempt_at = now(db) + timedelta(seconds=delay)
        job.status, job.stage = "queued", "retry_wait"
    else:
        target(db, job).status = "failed"
        job.status = job.stage = "failed"


def purge(db, ticket, storage):
    job = fence(db, ticket)
    workspace = ticket.workspace
    whole = ticket.kind == "cleanup"
    repos = select(Repository.id).where(Repository.workspace_id == workspace)
    if not whole:
        rid = UUID(job.input_json["repository_id"])
        repos = repos.where(Repository.id == rid, Repository.deleted_at.is_not(None))
        if not db.scalar(repos):
            raise LostLease
    snapshots = select(Snapshot.id).where(Snapshot.workspace_id == workspace, Snapshot.repository_id.in_(repos))
    # Bound work per lease. Repeating a whole large workspace on every lease
    # expiry could otherwise permanently stall physical cleanup.
    batch = db.execute(select(Snapshot.id, Snapshot.repository_id).where(
        Snapshot.id.in_(snapshots)).order_by(Snapshot.id).limit(6)).all()
    partial = len(batch) > 5
    if partial:
        snapshots = [sid for sid, _ in batch[:5]]
    for sid, repo_id in batch[:5]:
        storage.vectors.purge_snapshot(db, workspace, repo_id, sid)
    # Delete SQL last. A rollback can safely repeat the same Qdrant filters.
    db.execute(update(Repository).where(Repository.id.in_(repos)).values(active_snapshot_id=None))
    db.execute(delete(IdempotencyKey).where(IdempotencyKey.workspace_id == workspace,
                                             IdempotencyKey.repository_id.in_(repos)))
    from ..database.models import GeneratedTest, Patch, Roadmap
    for model in (GeneratedTest, Roadmap):
        db.execute(delete(model).where(model.snapshot_id.in_(snapshots)))
    for thread in db.scalars(select(Patch.graph_thread_id).where(Patch.snapshot_id.in_(snapshots))):
        from .approval import saver
        saver(db).delete_thread(thread)
    db.execute(delete(Patch).where(Patch.snapshot_id.in_(snapshots)))
    db.execute(delete(ReviewFinding).where(ReviewFinding.snapshot_id.in_(snapshots)))
    db.execute(delete(Review).where(Review.snapshot_id.in_(snapshots)))
    conversations = select(Conversation.id).where(Conversation.snapshot_id.in_(snapshots))
    db.execute(delete(Message).where(Message.conversation_id.in_(conversations)))
    db.execute(delete(Conversation).where(Conversation.snapshot_id.in_(snapshots)))
    db.execute(delete(CodeChunk).where(CodeChunk.snapshot_id.in_(snapshots)))
    db.execute(delete(SourceFile).where(SourceFile.snapshot_id.in_(snapshots)))
    db.execute(delete(Job).where(Job.workspace_id == workspace, Job.snapshot_id.in_(snapshots)))
    db.execute(delete(Snapshot).where(Snapshot.id.in_(snapshots)))
    fence(db, ticket)
    if partial:
        job.status, job.stage = "queued", "cleaning"
        job.lease_owner = job.lease_until = None
        return
    db.execute(delete(Repository).where(Repository.id.in_(repos)))
    if whole:
        db.execute(delete(IngestionUsage).where(IngestionUsage.scope == str(workspace)))
        db.execute(delete(Job).where(Job.workspace_id == workspace))
        db.execute(delete(Workspace).where(Workspace.id == workspace))
    else:
        finish(job, {"type": "repository", "id": str(rid)})
