import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.security import APIKeyCookie
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from ..core.config import GitHubSettings
from ..core.errors import ApiError
from ..database.models import (
    CodeChunk,
    Job,
    Repository,
    Snapshot,
    SourceFile,
    Workspace,
)
from ..services import admission, artifacts, jobs, reports, sessions
from ..services.review_types import ReviewRequest, Role, Severity
from .schemas import (
    Accepted,
    ChatReceipt,
    ChatRequest,
    DecisionBody,
    DecisionResult,
    ErrorInfo,
    ErrorResponse,
    FindingPage,
    FixRequest,
    GeneratedResult,
    GenerateTests,
    JobInfo,
    JobResult,
    LearnReceipt,
    LearnRequest,
    MessagePage,
    PatchPreview,
    PatchReceipt,
    Progress,
    RepositoryInfo,
    RepositoryPage,
    ReviewInfo,
    ReviewPage,
    ReviewReceipt,
    Revoked,
    RoadmapResult,
    SessionCreated,
    SessionInfo,
    SnapshotInfo,
    SnapshotPage,
    SnapshotSummary,
    Submission,
    TestsReceipt,
    Unlock,
)

router = APIRouter(prefix="/api/v1", responses={
    status: {"model": ErrorResponse} for status in (400, 401, 403, 404, 409, 422, 429, 500, 502, 503)
})


def database(request: Request):
    expired = False
    try:
        with request.app.state.transaction() as db:
            try:
                yield db
            except sessions.Expired as exc:
                # Only this denial commits a state change. Other failures roll back.
                sessions.revoke(db, exc.workspace)
                expired = True
        if expired:
            raise ApiError("SESSION_EXPIRED")
    except SQLAlchemyError as exc:
        logging.getLogger(__name__).warning("Database request failed (%s)", type(exc).__name__)
        raise ApiError("STORAGE_BUSY" if isinstance(exc, PoolTimeout) else "STORAGE_UNAVAILABLE") from None


DB = Annotated[Session, Depends(database, scope="function")]


def cookie_options(request: Request):
    secure = request.app.state.settings.production
    return {"key": "__Host-wave_session" if secure else "wave_session",
            "path": "/" if secure else "/api/v1", "httponly": True, "secure": secure, "samesite": "lax"}


session_cookie = APIKeyCookie(name="wave_session", auto_error=False, scheme_name="WorkspaceSession",
                              description="Development session issued by POST /api/v1/sessions. "
                                          "Use the browser cookie automatically. Never paste credentials.")


def current_workspace(request: Request, response: Response, db: DB,
                      cookie: Annotated[str | None, Depends(session_cookie)]) -> Workspace:
    options = cookie_options(request)
    token = request.cookies.get(options["key"]) if request.app.state.settings.production else cookie
    workspace = sessions.authenticate(db, token)
    if not (request.method == "DELETE" and request.scope["path"] == "/api/v1/sessions/me"):
        response.set_cookie(value=token, max_age=int(sessions.IDLE.total_seconds()), **options)
    return workspace


Current = Annotated[Workspace, Depends(current_workspace)]


@router.post("/sessions", status_code=201)
def start(request: Request, response: Response, db: DB) -> SessionCreated:
    workspace, token = sessions.create_session(db)
    response.set_cookie(value=token, max_age=int(sessions.IDLE.total_seconds()), **cookie_options(request))
    return SessionCreated(workspace_id=workspace.id, expires_at=workspace.expires_at)


@router.get("/sessions/me")
def me(request: Request, workspace: Current, db: DB) -> SessionInfo:
    access = request.app.state.access
    enabled = bool(access and access.allowed(workspace))
    return SessionInfo(workspace_id=workspace.id, expires_at=workspace.expires_at, live_enabled=enabled,
                       ai_requests_remaining=access.remaining(db, workspace.id) if enabled else None,
                       ingestion_allowed=enabled or not request.app.state.settings.production,
                       live_available=bool(access and access.enabled()),
                       live_until=workspace.live_until if enabled else None)


@router.delete("/sessions/me", status_code=202)
def end(request: Request, response: Response, workspace: Current, db: DB) -> Revoked:
    job = sessions.revoke(db, workspace)
    response.delete_cookie(**cookie_options(request))
    return Revoked(job_id=job.id, status=job.status)


def unlock(request: Request, body: Unlock, workspace: Current, db: DB):
    access = request.app.state.access
    if not access:
        raise ApiError("LIVE_ACCESS_REQUIRED")
    access.unlock(workspace, body.access_code)
    return me(request, workspace, db)


def authorized(request, workspace):
    access = request.app.state.access
    return bool(access and access.allowed(workspace))


def permission(request, workspace, key, resolve):
    if authorized(request, workspace):
        return resolve()
    # Existing in-process smoke fixtures can only target their exact pinned scope.
    return getattr(request.app.state, key, None) if not request.app.state.access else None


def summary(row: Snapshot):
    return SnapshotSummary(id=row.id, created_at=jobs.as_utc(row.created_at),
                           branch=row.branch, commit_sha=row.commit_sha, status=row.status,
                           semantic_indexed=row.status in ("ready", "outdated"))


@router.get("/repositories/{id}")
def repository(id: UUID, workspace: Current, db: DB) -> RepositoryInfo:
    repo = admission.owned(db, workspace.id, id)
    return info(repo, db.get(Snapshot, repo.active_snapshot_id) if repo.active_snapshot_id else None)


def info(repo, active):
    return RepositoryInfo(id=repo.id, created_at=jobs.as_utc(repo.created_at), owner=repo.owner, name=repo.name,
                          active_snapshot=summary(active) if active else None,
                          coverage=active.coverage_json if active else None,
                          summary=active.summary_json if active else None)


Key = Annotated[str | None, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")]
Limit = Annotated[int, Query(ge=1, le=100)]


@router.post("/repositories", status_code=202)
def submit(body: Submission, request: Request, workspace: Current, db: DB, key: Key = None) -> Accepted:
    """Queue public GitHub ingestion and local indexing. Poll the same job until publication."""
    return admission.submit(db, workspace.id, request.app.state.settings, key, url=body.url,
                            granted=authorized(request, workspace))


@router.post("/repositories/{id}/reindex", status_code=202)
def reindex(id: UUID, request: Request, workspace: Current, db: DB, key: Key = None) -> Accepted:
    """Build a new snapshot and replace the active index only after validation."""
    return admission.submit(db, workspace.id, request.app.state.settings, key, repository=id,
                            granted=authorized(request, workspace))


@router.delete("/repositories/{id}", status_code=202)
def remove(id: UUID, workspace: Current, db: DB) -> Revoked:
    job = admission.remove(db, workspace.id, id)
    return Revoked(job_id=job.id, status=job.status)


@router.get("/repositories")
def repositories(workspace: Current, db: DB, cursor: UUID | None = None, limit: Limit = 20) -> RepositoryPage:
    query = select(Repository, Snapshot).outerjoin(Snapshot, Snapshot.id == Repository.active_snapshot_id).where(
        Repository.workspace_id == workspace.id, Repository.deleted_at.is_(None))
    if cursor:
        query = query.where(Repository.id > cursor)
    rows = db.execute(query.order_by(Repository.id).limit(limit + 1)).all()
    return RepositoryPage(items=[info(*pair) for pair in rows[:limit]],
                          next_cursor=rows[limit-1][0].id if len(rows) > limit else None)


@router.get("/repositories/{id}/snapshots")
def snapshots(id: UUID, workspace: Current, db: DB, cursor: UUID | None = None,
              limit: Limit = 20) -> SnapshotPage:
    admission.owned(db, workspace.id, id)
    query = jobs.snapshots(workspace.id).where(Snapshot.repository_id == id)
    if cursor:
        query = query.where(Snapshot.id > cursor)
    rows = db.scalars(query.order_by(Snapshot.id).limit(limit + 1)).all()
    return SnapshotPage(items=[summary(row) for row in rows[:limit]],
                        next_cursor=rows[limit-1].id if len(rows) > limit else None)


def job_error(raw):
    if not raw:
        return None
    error = ErrorInfo.model_validate(raw)
    if error.code == "REPOSITORY_TOO_LARGE":
        limits = GitHubSettings()
        error.message = (
            f"Repository exceeds import limits. Choose a smaller public Python repository "
            f"with at most {limits.max_eligible_files} eligible files and "
            f"{limits.max_source_bytes:,} source bytes. Large or incomplete file trees are also rejected."
        )
    return error


@router.get("/snapshots/{id}")
def snapshot(id: UUID, workspace: Current, db: DB) -> SnapshotInfo:
    row = jobs.require(db.scalar(jobs.snapshots(workspace.id).where(Snapshot.id == id)))
    files = db.scalars(select(SourceFile.path).where(SourceFile.snapshot_id == id).order_by(SourceFile.path))
    failure = None
    if row.status == "failed":
        failure = job_error(db.scalar(select(Job.error_json).where(
            Job.workspace_id == workspace.id, Job.snapshot_id == row.id,
            Job.type.in_(("ingest", "index")), Job.status == "failed"
        ).order_by(Job.created_at.desc()).limit(1)))
    info = row.summary_json
    if info and row.status in ("ready", "outdated"):
        # Limit response size even for files with thousands of tiny functions.
        symbols = db.execute(select(SourceFile.path, CodeChunk.symbol, CodeChunk.symbol_type)
                             .join(CodeChunk, CodeChunk.source_file_id == SourceFile.id)
                             .where(SourceFile.snapshot_id == row.id, CodeChunk.snapshot_id == row.id,
                                    CodeChunk.symbol.is_not(None))
                             .distinct().order_by(SourceFile.path, CodeChunk.symbol, CodeChunk.symbol_type)
                             .limit(201)).all()
        info = {**info, "symbol_preview": [
            {"path": path, "name": name, "kind": kind} for path, name, kind in symbols[:200]
        ], "more_symbols": len(symbols) > 200}
    return SnapshotInfo(**summary(row).model_dump(), repository_id=row.repository_id, failure=failure,
                        coverage=row.coverage_json, summary=info, tree=list(files))


@router.post("/chat", status_code=202)
def ask(body: ChatRequest, request: Request, workspace: Current, db: DB, key: Key = None) -> ChatReceipt:
    """Queue snapshot-pinned chat. Live access requires a current grant."""
    from ..services import chat
    return chat.submit(db, workspace.id, body, key, permission(
        request, workspace, "chat_scope", lambda: artifacts.scope_for(db, workspace.id, body.snapshot_id)),
                       request.app.state.settings.max_chat_per_minute_per_workspace)


@router.get("/conversations/{id}/messages")
def messages(id: UUID, workspace: Current, db: DB, cursor: UUID | None = None, limit: Limit = 20) -> MessagePage:
    from ..services import chat
    return chat.page(db, workspace.id, id, cursor, limit)


@router.get("/jobs/{id}")
def job_status(id: UUID, workspace: Current, db: DB) -> JobInfo:
    """Poll every 2-5 seconds. Progress counts measured work within the current stage."""
    job = jobs.require(db.scalar(jobs.job_query(workspace.id, id)))
    result = job.result_json or {}
    progress = result.get("progress")
    return JobInfo(id=id, created_at=jobs.as_utc(job.created_at), snapshot_id=job.snapshot_id,
                   type=job.type, stage=job.stage, status=job.status,
                   progress=Progress.model_validate(progress) if progress else None,
                   result=JobResult.model_validate(result) if job.status in ("succeeded", "partial") and result else None,
                   error=job_error(job.error_json))


@router.post("/reviews", status_code=202)
def request_review(body: ReviewRequest, request: Request, workspace: Current, db: DB, key: Key = None) -> ReviewReceipt:
    """Queue one ready snapshot. Locked sessions run only local analyzers."""
    use_ai = authorized(request, workspace) and request.app.state.access.remaining(db, workspace.id) > 0
    return reports.submit(db, workspace, body.snapshot_id, key, live=use_ai)


@router.get("/reviews")
def reviews(workspace: Current, db: DB, repository_id: UUID | None = None, snapshot_id: UUID | None = None,
            cursor: UUID | None = None, limit: Limit = 20) -> ReviewPage:
    return reports.list_reviews(db, workspace.id, repository_id, snapshot_id, cursor, limit)


@router.get("/reviews/{id}")
def review_report(id: UUID, workspace: Current, db: DB) -> ReviewInfo:
    return reports.detail(db, workspace.id, id)


@router.get("/reviews/{id}/findings")
def findings(id: UUID, workspace: Current, db: DB, severity: Severity | None = None, category: Role | None = None,
             cursor: UUID | None = None, limit: Limit = 20) -> FindingPage:
    return reports.findings(db, workspace.id, id, severity, category, cursor, limit)


@router.post("/fixes", status_code=202)
def request_fix(body: FixRequest, request: Request, workspace: Current, db: DB, key: Key = None) -> PatchReceipt:
    from ..services import patches
    return patches.submit(db, workspace.id, body.finding_id, key, permission(
        request, workspace, "fix_scope", lambda: patches.scoped(patches.load(db, workspace.id, body.finding_id))))


@router.get("/fixes/{id}")
def patch_preview(id: UUID, workspace: Current, db: DB) -> PatchPreview:
    from ..services import patches
    return patches.preview(db, workspace.id, id)


@router.post("/fixes/{id}/approve")
def approve(id: UUID, body: DecisionBody, workspace: Current, db: DB) -> DecisionResult:
    from ..services import patches
    return patches.decide(db, workspace.id, id, body.patch_digest, "approved")


@router.post("/fixes/{id}/reject")
def reject(id: UUID, body: DecisionBody, workspace: Current, db: DB) -> DecisionResult:
    from ..services import patches
    return patches.decide(db, workspace.id, id, body.patch_digest, "rejected")


@router.get("/fixes/{id}/download", response_class=Response, responses={200: {"content": {"text/x-diff": {}}}})
def download_patch(id: UUID, request: Request, workspace: Current, db: DB) -> Response:
    from ..services import patches
    data = patches.download(db, workspace.id, id, getattr(request.app.state, "freshness_transport", None))
    return Response(data, media_type="text/x-diff",
                    headers={"Content-Disposition": f'attachment; filename="wave-{id}.patch"',
                             "X-Content-Type-Options": "nosniff"})


@router.post("/tests", status_code=202)
def generate_tests(body: GenerateTests, request: Request, workspace: Current, db: DB, key: Key = None) -> TestsReceipt:
    return artifacts.submit(db, workspace.id, "tests", body, permission(
        request, workspace, "artifact_scope", lambda: artifacts.scope_for(db, workspace.id, body.snapshot_id)), key)


@router.get("/tests/{id}")
def generated_tests(id: UUID, workspace: Current, db: DB) -> GeneratedResult:
    return artifacts.get_test(db, workspace.id, id)


@router.get("/tests/{id}/download", response_class=Response, responses={200: {"content": {"text/plain": {}}}})
def download_tests(id: UUID, workspace: Current, db: DB) -> Response:
    artifact = artifacts.get_test(db, workspace.id, id)
    if not artifact["code"]:
        raise ApiError("VALIDATION_ERROR")
    return Response(artifact["code"], media_type="text/plain",
                    headers={"Content-Disposition": f'attachment; filename="{artifact["suggested_filename"]}"',
                             "X-Content-Type-Options": "nosniff"})


@router.post("/learning/roadmaps", status_code=202)
def request_roadmap(body: LearnRequest, request: Request, workspace: Current, db: DB, key: Key = None) -> LearnReceipt:
    return artifacts.submit(db, workspace.id, "roadmap", body, permission(
        request, workspace, "artifact_scope", lambda: artifacts.scope_for(
            db, workspace.id, reports.detail(db, workspace.id, body.review_id)["snapshot_id"])), key)


@router.get("/learning/roadmaps/{id}")
def roadmap(id: UUID, workspace: Current, db: DB) -> RoadmapResult:
    return artifacts.get_roadmap(db, workspace.id, id)
