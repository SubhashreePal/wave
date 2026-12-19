"""Workspace-locked review admission and scoped read models."""
from datetime import timedelta

from sqlalchemy import delete, select

from ..core.errors import ApiError
from ..database.models import IdempotencyKey, Job, Review, ReviewFinding, Snapshot
from ..database.vectors import Scope
from . import admission, jobs, semantic


def submit(db, workspace, sid, key, *, live=False):
    # Session authentication holds this workspace's row lock until commit.
    wid = workspace.id
    snap = jobs.require(db.scalar(jobs.snapshots(wid).where(Snapshot.id == sid)))
    scope = Scope(workspace_id=wid, repository_id=snap.repository_id, snapshot_id=sid)
    now = jobs.utcnow()
    if key:
        hashed, digest = admission.digest(key), admission.digest(str(sid))
        cached = db.get(IdempotencyKey, (wid, "reviews", hashed))
        if cached and jobs.as_utc(cached.expires_at) > now:
            if cached.body_digest != digest:
                raise ApiError("IDEMPOTENCY_CONFLICT")
            admission.owned(db, wid, cached.repository_id)
            return cached.result_json
        db.execute(delete(IdempotencyKey).where(IdempotencyKey.workspace_id == wid,
                                               IdempotencyKey.expires_at <= now))
    sha = semantic.ready(db, scope)
    active = db.scalar(select(Job).where(Job.workspace_id == wid, Job.status.in_(jobs.ACTIVE)))
    if active:
        if not key and active.type == "review" and active.snapshot_id == sid:
            rid = jobs.require(db.scalar(select(Review.id).where(Review.job_id == active.id)))
            return dict(review_id=rid, job_id=active.id)
        raise ApiError("JOB_ALREADY_ACTIVE")
    if workspace.last_review_at and jobs.as_utc(workspace.last_review_at) + timedelta(hours=1) > now:
        raise ApiError("QUOTA_EXHAUSTED")
    job = jobs.create_job(db, wid, "review", sid, inputs={"live": live})
    job.stage = "queued"
    row = Review(job_id=job.id, snapshot_id=sid, commit_sha=sha)
    workspace.last_review_at = now
    db.add(row)
    db.flush()
    receipt = dict(review_id=str(row.id), job_id=str(job.id))
    if key:
        db.add(IdempotencyKey(workspace_id=wid, repository_id=snap.repository_id, route="reviews",
                              key=hashed, body_digest=digest, result_json=receipt, expires_at=now+timedelta(hours=24)))
    return receipt


def visible(wid):
    owned = jobs.snapshots(wid).with_only_columns(Snapshot.id)
    return select(Review, Snapshot.repository_id).join(Snapshot, Review.snapshot_id == Snapshot.id).where(
        Review.snapshot_id.in_(owned), Review.commit_sha == Snapshot.commit_sha)


def info(row, repository):
    return dict(id=row.id, job_id=row.job_id, repository_id=repository, snapshot_id=row.snapshot_id,
                commit_sha=row.commit_sha, status=row.status, created_at=jobs.as_utc(row.created_at),
                started_at=jobs.as_utc(row.started_at) if row.started_at else None,
                finished_at=jobs.as_utc(row.finished_at) if row.finished_at else None,
                findings_count=row.summary_json.get("findings_count", 0), summary=row.summary_json,
                coverage=row.coverage_json, warnings=row.warnings_json.get("items", []), execution=row.execution_json)


def detail(db, wid, rid):
    return info(*jobs.require(db.execute(visible(wid).where(Review.id == rid)).first()))


def list_reviews(db, wid, repository, sid, cursor, limit):
    query = visible(wid)
    if repository:
        admission.owned(db, wid, repository)
        query = query.where(Snapshot.repository_id == repository)
    if sid:
        snap = jobs.require(db.scalar(jobs.snapshots(wid).where(Snapshot.id == sid)))
        if repository and snap.repository_id != repository:
            raise ApiError("RESOURCE_NOT_FOUND")
        query = query.where(Review.snapshot_id == sid)
    if cursor:
        jobs.require(db.scalar(query.where(Review.id == cursor)))
        query = query.where(Review.id > cursor)
    rows = db.execute(query.order_by(Review.id).limit(limit+1)).all()
    return dict(items=[info(*pair) for pair in rows[:limit]],
                next_cursor=rows[limit-1][0].id if len(rows) > limit else None)


def findings(db, wid, rid, severity, category, cursor, limit):
    review = detail(db, wid, rid)
    f = ReviewFinding
    query = select(f).where(f.review_id == rid, f.snapshot_id == review["snapshot_id"],
                            f.verification_status != "rejected")
    if severity:
        query = query.where(f.severity == severity)
    if category:
        query = query.where(f.category == category)
    if cursor:
        marker = jobs.require(db.scalar(query.where(f.id == cursor)))
        query = query.where(f.priority > marker.priority)
    rows = db.scalars(query.order_by(f.priority).limit(limit+1)).all()
    items = []
    for row in rows[:limit]:
        meta = row.provenance_json
        items.append(dict(id=row.id, review_id=rid, snapshot_id=row.snapshot_id, commit_sha=review["commit_sha"],
                          source_file_id=row.source_file_id, created_at=jobs.as_utc(row.created_at),
                          priority=row.priority, category=row.category, agent=meta["agent"],
                          title=row.title, explanation=row.explanation, impact=row.impact,
                          recommendation=row.recommendation, severity=row.severity, confidence=row.confidence,
                          verification_status=row.verification_status, file_path=meta["path"],
                          start_line=row.start_line, end_line=row.end_line, evidence=row.evidence,
                          static_rule_ids=meta["rules"], provenance=meta["observations"]))
    return dict(items=items, next_cursor=rows[limit-1].id if len(rows) > limit else None)
