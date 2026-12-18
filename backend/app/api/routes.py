from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.security import APIKeyCookie
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..core.errors import ApiError
from ..database.models import Repository, Snapshot, SourceFile, Workspace
from ..services import admission, artifacts, jobs, reports, sessions
from ..services.review_types import ReviewRequest, Role, Severity
from .schemas import (
    GenerateTests, GeneratedResult, TestsReceipt, LearnRequest, LearnReceipt, RoadmapResult,
    FixRequest, PatchReceipt, PatchPreview, DecisionBody, DecisionResult,
    ReviewReceipt, ReviewInfo, ReviewPage, FindingPage,
    ChatRequest, ChatReceipt, MessagePage,
    Accepted, RepositoryPage, SnapshotPage, Submission,
    ErrorInfo, ErrorResponse, JobInfo, JobResult, Progress, RepositoryInfo, Revoked,
    SessionCreated, SessionInfo, SnapshotInfo, SnapshotSummary, Unlock,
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
    except SQLAlchemyError:
        raise ApiError("STORAGE_UNAVAILABLE") from None


DB = Annotated[Session, Depends(database, scope="function")]


def cookie_options(request: Request):
    secure = request.app.state.settings.production
    return dict(key="__Host-wave_session" if secure else "wave_session",
                path="/" if secure else "/api/v1", httponly=True, secure=secure, samesite="lax")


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
def me(workspace: Current) -> SessionInfo:
    return SessionInfo(workspace_id=workspace.id, expires_at=workspace.expires_at, live_enabled=False)


@router.delete("/sessions/me", status_code=202)
def end(request: Request, response: Response, workspace: Current, db: DB) -> Revoked:
    job = sessions.revoke(db, workspace)
    response.delete_cookie(**cookie_options(request))
    return Revoked(job_id=job.id, status=job.status)


@router.post("/sessions/unlock", status_code=403, response_model=ErrorResponse)
def unlock(body: Unlock, workspace: Current):
    """Live AI remains disabled until provider quotas and access controls are approved."""
    raise ApiError("LIVE_ACCESS_REQUIRED")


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
    return admission.submit(db, workspace.id, request.app.state.settings, key, url=body.url)


@router.post("/repositories/{id}/reindex", status_code=202)
def reindex(id: UUID, request: Request, workspace: Current, db: DB, key: Key = None) -> Accepted:
    """Build a new snapshot and replace the active index only after validation."""
    return admission.submit(db, workspace.id, request.app.state.settings, key, repository=id)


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


@router.get("/snapshots/{id}")
def snapshot(id: UUID, workspace: Current, db: DB) -> SnapshotInfo:
    row = jobs.require(db.scalar(jobs.snapshots(workspace.id).where(Snapshot.id == id)))
    files = db.scalars(select(SourceFile.path).where(SourceFile.snapshot_id == id).order_by(SourceFile.path))
    return SnapshotInfo(**summary(row).model_dump(), repository_id=row.repository_id,
                        coverage=row.coverage_json, summary=row.summary_json, tree=list(files))


@router.post("/chat", status_code=202)
def ask(body: ChatRequest, request: Request, workspace: Current, db: DB, key: Key = None) -> ChatReceipt:
    """Queue snapshot-pinned chat. Normal application access remains locked."""
    from ..services import chat
    return chat.submit(db, workspace.id, body, key, getattr(request.app.state, "chat_scope", None),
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
                   error=ErrorInfo.model_validate(job.error_json) if job.error_json else None)


@router.post("/reviews", status_code=202)
def request_review(body: ReviewRequest, workspace: Current, db: DB, key: Key = None) -> ReviewReceipt:
    """Queue one ready snapshot. Normal operation runs only local analyzers."""
    return reports.submit(db, workspace, body.snapshot_id, key)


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
    return patches.submit(db, workspace.id, body.finding_id, key, getattr(request.app.state, "fix_scope", None))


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
    return artifacts.submit(db, workspace.id, "tests", body, getattr(request.app.state, "artifact_scope", None), key)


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
    return artifacts.submit(db, workspace.id, "roadmap", body, getattr(request.app.state, "artifact_scope", None), key)


@router.get("/learning/roadmaps/{id}")
def roadmap(id: UUID, workspace: Current, db: DB) -> RoadmapResult:
    return artifacts.get_roadmap(db, workspace.id, id)
