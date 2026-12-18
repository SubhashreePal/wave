"""Workspace-locked fix admission, single-attempt generation and human decisions."""
import asyncio
import hashlib
from dataclasses import asdict
from datetime import timedelta

from sqlalchemy import delete, select

from ..core.config import GitHubSettings
from ..core.errors import ApiError
from ..database.models import IdempotencyKey, Patch, Repository, Snapshot
from ..database.vectors import Scope
from . import admission, approval, fixes, jobs
from . import ingestion as ops
from .github import GitHubClient, GitHubError
from .patch_validation import InvalidPatch, apply_diff


def digest(diff):
    return hashlib.sha256(diff.encode("utf8")).hexdigest()


def load(db, wid, fid):
    try:
        return fixes.context(db, wid, fid)
    except InvalidPatch:
        raise ApiError("VALIDATION_ERROR") from None


def scoped(ctx):
    src = ctx.source
    return Scope(workspace_id=src.workspace_id, repository_id=src.repository_id, snapshot_id=src.snapshot_id)


def submit(db, wid, fid, key, allowed):
    ctx = load(db, wid, fid)
    src = ctx.source
    if allowed != scoped(ctx):
        raise ApiError("LIVE_ACCESS_REQUIRED")
    now = jobs.utcnow()
    if key:
        hashed, body = admission.digest(key), admission.digest(str(fid))
        cached = db.get(IdempotencyKey, (wid, "fixes", hashed))
        if cached and jobs.as_utc(cached.expires_at) > now:
            if cached.body_digest != body:
                raise ApiError("IDEMPOTENCY_CONFLICT")
            return cached.result_json
        db.execute(delete(IdempotencyKey).where(IdempotencyKey.workspace_id == wid,
                                               IdempotencyKey.expires_at <= now))
    job = jobs.create_job(db, wid, "fix", src.snapshot_id)
    patch = Patch(job_id=job.id, finding_id=fid, snapshot_id=job.snapshot_id, commit_sha=src.commit_sha,
                  source_hash=src.content_hash, blob_sha=src.blob_sha)
    db.add(patch)
    db.flush()
    receipt = {"patch_id": str(patch.id), "job_id": str(job.id)}
    if key:
        db.add(IdempotencyKey(workspace_id=wid, repository_id=src.repository_id, route="fixes",
                              key=hashed, body_digest=body, result_json=receipt, expires_at=now+timedelta(hours=24)))
    return receipt


def owned(db, wid, pid):
    return jobs.require(db.scalar(select(Patch).where(
        Patch.id == pid, Patch.snapshot_id.in_(jobs.snapshots(wid).with_only_columns(Snapshot.id))
    ).with_for_update()))


def pinned(db, wid, patch):
    ctx = load(db, wid, patch.finding_id)
    src = ctx.source
    if (src.snapshot_id, src.commit_sha, src.content_hash, src.blob_sha) != (
            patch.snapshot_id, patch.commit_sha, patch.source_hash, patch.blob_sha):
        raise ApiError("SNAPSHOT_STALE")
    return ctx


def for_job(db, job):
    return db.scalar(select(Patch).where(Patch.job_id == job.id, Patch.snapshot_id == job.snapshot_id))


def failed(db, job, code):
    row = for_job(db, job)
    if row:
        row.applicability_status = "invalid"
        row.validation = {"reason": code}
        row.validated_at = ops.now(db)
    job.status = job.stage = "failed"
    job.lease_owner = job.lease_until = None
    job.error_json = ops.error(code, False, {})


def begin(db, ticket, allowed):
    job = ops.fence(db, ticket)
    row = jobs.require(for_job(db, job))
    if allowed != scoped(pinned(db, ticket.workspace, row)):
        raise ApiError("LIVE_ACCESS_REQUIRED")
    job.stage = "generating"
    return row.finding_id


def validating(db, ticket):
    job = ops.fence(db, ticket)
    job.stage = for_job(db, job).applicability_status = "validating"


def publish(db, ticket, result):
    job = ops.fence(db, ticket)
    row = jobs.require(for_job(db, job))
    ctx = pinned(db, ticket.workspace, row)
    if (result.finding_id != row.finding_id or result.snapshot_id != row.snapshot_id
            or result.commit_sha != row.commit_sha or result.source_hash != row.source_hash
            or result.evidence_ids != ctx.observation.evidence.chunk_ids):
        raise ApiError("SNAPSHOT_STALE")
    row.validated_at = ops.now(db)
    row.validation = asdict(result.validation) if result.validation else {"reason": result.status}
    row.details = {"tokens": result.tokens, "file": ctx.source.path, "review_id": str(ctx.review_id),
                   "evidence_ids": list(map(str, result.evidence_ids)), "severity": result.severity,
                   "confidence": result.confidence, "verification": result.verification_status}
    draft = result.draft
    if draft:
        row.explanation = draft.why
        row.details.update(draft.model_dump(exclude={"diff", "why", "ref"}))
    if result.status == "proposed" and draft and result.validation and not result.validation.reason:
        row.diff = draft.diff
        row.digest = digest(row.diff)
        row.applicability_status, row.approval_status = "valid", "pending"
        verify(db, row, ctx, start=True)
    else:
        row.applicability_status = "invalid"
    ops.fence(db, ticket)
    ops.finish(job, {"type": "patch", "id": str(row.id)})


async def run(worker, ticket):
    fid = await worker.call(begin, ticket, worker.fix_scope)
    if not worker.fix_provider:
        raise ApiError("LIVE_ACCESS_REQUIRED")
    result = await fixes.propose(worker.transaction, ticket.workspace, fid, worker.fix_provider,
                                 on_validate=lambda: worker.call(validating, ticket))
    await worker.call(publish, ticket, result)


def verify(db, row, ctx, *, start=False, decision=None):
    if (row.applicability_status != "valid" or not row.diff or digest(row.diff) != row.digest
            or not row.validation.get("syntax") or not row.validation.get("structural")
            or row.validation.get("reason")
            or (row.approval_status == "approved" and row.approved_digest != row.digest)):
        raise ApiError("APPROVAL_CONFLICT")
    ev = ctx.observation.evidence
    try:
        apply_diff(ctx.source, row.diff, ev.start_line, ev.end_line)
    except InvalidPatch:
        raise ApiError("APPROVAL_CONFLICT") from None
    approval.transition(db, row, start=start, decision=decision)


def preview(db, wid, pid):
    row = owned(db, wid, pid)
    if row.applicability_status == "valid":
        verify(db, row, pinned(db, wid, row))
    reason = row.validation.get("reason")
    return {"id": pid, "job_id": row.job_id, "finding_id": row.finding_id, "snapshot_id": row.snapshot_id,
            "commit_sha": row.commit_sha, "source_hash": row.source_hash, "diff": row.diff,
            "patch_digest": row.digest, "approval_status": row.approval_status,
            "applicability_status": row.applicability_status, "explanation": row.explanation,
            "validation": row.validation, "details": row.details, "warnings": [reason] if reason else [],
            **{k: jobs.as_utc(v) if (v := getattr(row, k)) else None
               for k in ("created_at", "validated_at", "decided_at")}}


def decide(db, wid, pid, supplied, decision):
    row = owned(db, wid, pid)
    if row.approval_status not in ("pending", decision) or row.digest != supplied:
        raise ApiError("APPROVAL_CONFLICT")
    verify(db, row, pinned(db, wid, row), decision=decision)
    if row.approval_status == "pending":
        # Query the database clock before dirtying the row. A SELECT may autoflush.
        row.decided_at = ops.now(db)
        row.approval_status = decision
        if decision == "approved":
            row.approved_digest = supplied
    return {"patch_id": pid, "status": decision}


async def fresh(owner, name, branch, sha, transport):
    settings = (GitHubSettings(max_transient_retries=0) if transport is None else
                GitHubSettings(_env_file=None, github_token=None, max_transient_retries=0))
    try:
        async with asyncio.timeout(12), GitHubClient(
                f"https://github.com/{owner}/{name}", settings, transport=transport) as client:
            meta = await client.metadata()
            if (meta["private"] is not False or meta["visibility"] != "public"
                    or meta["owner"]["login"].lower() != client.owner or meta["name"].lower() != client.name
                    or meta["default_branch"] != branch):
                raise ApiError("SNAPSHOT_STALE")
            if (await client.branch(branch))["commit"]["sha"] != sha:
                raise ApiError("SNAPSHOT_STALE")
    except (GitHubError, KeyError, TypeError, ValueError, AttributeError, TimeoutError):
        raise ApiError("UPSTREAM_INVALID_RESPONSE") from None


def download(db, wid, pid, transport):
    from anyio.from_thread import run as await_async

    row = owned(db, wid, pid)
    if row.approval_status != "approved":
        raise ApiError("APPROVAL_CONFLICT")
    ctx = pinned(db, wid, row)
    verify(db, row, ctx)
    repo = db.get(Repository, ctx.source.repository_id)
    snap = db.get(Snapshot, row.snapshot_id)
    await_async(fresh, repo.owner, repo.name, snap.branch, row.commit_sha, transport)
    return row.diff.encode("utf8")
