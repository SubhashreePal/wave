"""Leased review execution. SQL publication is the only visibility boundary."""
from collections import Counter
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import func, select

from ..database.models import CodeChunk, Review, Snapshot, SourceFile
from ..database.vectors import Scope
from . import ingestion as ops, jobs, semantic
from .consolidation import verified_findings
from .review_types import ReviewRequest


def claim(db, job, current, retries):
    row = db.scalar(select(Review).where(Review.job_id == job.id, Review.snapshot_id == job.snapshot_id))
    if not row or job.attempts >= retries + 1:
        job.status, job.stage = "failed", "interrupted"
        job.lease_owner = job.lease_until = None
        job.error_json = ops.error("REVIEW_FAILED", False, {"reason": "interrupted"})
        if row:
            row.status, row.finished_at = "failed", current
            row.warnings_json = {"items": ["interrupted"]}
        return False
    row.status, row.started_at = "running", row.started_at or current
    return True


def locked(db, ticket):
    job = ops.fence(db, ticket)
    row = db.scalar(select(Review).where(Review.job_id == job.id, Review.status == "running",
                                        Review.snapshot_id == job.snapshot_id))
    if not row or ticket.kind != "review":
        raise ops.LostLease
    return job, row


def progress(n):
    return {"progress": {"completed": n, "total": 3, "unit": "stages"}}


def begin(db, ticket):
    job, row = locked(db, ticket)
    snap = jobs.require(db.scalar(jobs.snapshots(ticket.workspace).where(Snapshot.id == row.snapshot_id)))
    scope = Scope(workspace_id=ticket.workspace, repository_id=snap.repository_id, snapshot_id=snap.id)
    if semantic.ready(db, scope) != row.commit_sha:
        raise LookupError("Invalid review pin")
    job.stage, job.result_json = "static_analysis", progress(0)
    return scope, bool(row.execution_json.get("reserved_roles"))


def reserve(db, ticket, role):
    # Persist before calling the provider. A crash after this point must not
    # replay potentially charged work, even if the outcome is unknown.
    job, row = locked(db, ticket)
    roles = row.execution_json.get("reserved_roles", [])
    if role in roles or len(roles) >= 3:
        raise ops.LostLease
    row.execution_json = row.execution_json | {"reserved_roles": [*roles, role], "unknown_outcomes": [*roles, role]}
    job.stage = "specialists"


def publish(db, ticket, scope, state, mode):
    job, row = locked(db, ticket)
    if (state["scope"] != scope or scope.workspace_id != ticket.workspace or scope.snapshot_id != row.snapshot_id
            or state["commit_sha"] != row.commit_sha or semantic.ready(db, scope) != row.commit_sha):
        raise LookupError("Snapshot mismatch")
    findings = verified_findings(db, scope, row.commit_sha, row.id, state["findings"])
    coverage = state["summary"].coverage.model_dump(mode="json")
    warnings = list(state["errors"])
    if mode != "specialists":
        warnings.append(mode)
        coverage["ai_omitted_files"] = sorted(set(coverage["skipped_files"]).union(
            *(r.scanned for r in state["static_results"])))
        coverage["eligible_python_chunks"] = db.scalar(
            select(func.count()).select_from(CodeChunk)
            .join(SourceFile, CodeChunk.source_file_id == SourceFile.id)
            .where(CodeChunk.snapshot_id == row.snapshot_id, SourceFile.language == "Python")
        )
    if coverage["ai_omitted_files"]:
        warnings.append("incomplete_ai_coverage")
    runs = {k: v.model_dump(mode="json", exclude={"rows"}) for k, v in state.get("runs", {}).items()}
    row.execution_json = row.execution_json | {
        "mode": mode, "attempts": job.attempts, "agents": runs,
        "unknown_outcomes": sorted(set(row.execution_json.get("reserved_roles", [])) - runs.keys()),
        "requests": sum(v["attempted"] for v in runs.values()),
        "reported_tokens": sum(v["tokens"] or 0 for v in runs.values()),
        "unknown_token_counts": sum(v["attempted"] and v["tokens"] is None for v in runs.values()),
        "static": {r.tool: {"version": r.version, "scanned": len(r.scanned), "errors": list(r.errors)}
                   for r in state["static_results"]}}
    row.coverage_json = coverage
    row.warnings_json = {"items": warnings}
    row.summary_json = {"findings_count": len(findings), "observations": len(state["findings"]),
                        "severity": dict(Counter(f.severity for f in findings)),
                        "category": dict(Counter(f.category for f in findings)),
                        "workflow_completed": True, "coverage_complete": not warnings and state["status"] == "succeeded"}
    db.add_all(findings)
    db.flush()
    ops.fence(db, ticket)
    row.finished_at = ops.now(db)
    row.status = "failed" if state["status"] == "failed" else (
        "partial" if warnings or state["status"] == "partial" else "succeeded")
    ops.finish(job, progress(3) | {"type": "review", "id": str(row.id)})
    job.status = row.status
    if row.status == "failed":
        job.error_json = ops.error("REVIEW_FAILED", False, {"reason": "analysis_failed"})


def fail(db, ticket, retries, code):
    job, row = locked(db, ticket)
    retry = job.attempts <= retries and code == "STORAGE_UNAVAILABLE"
    job.error_json = ops.error("REVIEW_FAILED", retry, {"reason": code})
    job.lease_owner = job.lease_until = None
    row.status = job.status = "queued" if retry else "failed"
    job.stage = "retry_wait" if retry else "failed"
    row.warnings_json = {"items": [code]}
    if retry:
        job.next_attempt_at = ops.now(db) + timedelta(seconds=2**job.attempts)
    else:
        row.finished_at = ops.now(db)


async def run(worker, ticket):
    from .review import run_review

    scope, interrupted = await worker.call(begin, ticket)
    team = worker.review_team
    if interrupted or not team or team.scope != scope:
        team = None
    else:
        team = replace(team, before_call=lambda db, role: reserve(db, ticket, role))

    def advance(db, n):
        job, _ = locked(db, ticket)
        job.stage = "evidence_selection" if n == 1 else "publishing"
        job.result_json = progress(n)

    state = await run_review(worker.transaction, scope.workspace_id, scope.repository_id,
                             ReviewRequest(snapshot_id=scope.snapshot_id), team=team, on_static=lambda db: advance(db, 1))
    await worker.call(advance, 2)
    mode = "specialists" if team else ("interrupted_specialists" if interrupted else "live_ai_disabled")
    await worker.call(publish, ticket, scope, state, mode)
