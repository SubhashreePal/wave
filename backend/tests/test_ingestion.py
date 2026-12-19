"""Offline ASGI + SQLite. GitHub uses synthetic blobs. Qdrant uses a temporary directory."""
import asyncio
from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from qdrant_client import models as q
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.core.config import GitHubSettings
from app.database.models import Job, Repository, Snapshot, SourceFile, Workspace
from app.database.vectors import META, Scope, VectorStore
from app.services import ingestion as ops, jobs
from app.services.github import GitHubError
from app.services.retrieval import retrieve
from app.services.worker import Worker
from test_github import COMMIT, ROOT, TREE, TEXT, blob, fixture, mock_client
from test_sessions import START, ME, api, browser, check_error, engine, anyio_backend
from test_storage import local, embeddings

pytestmark = pytest.mark.anyio
REPOS = "/api/v1/repositories"
JOBS = "/api/v1/jobs/"
BODY = {"url": ROOT}
KEY = {"Idempotency-Key": "retry-1"}


@pytest.fixture
def app(engine):
    return api(engine, worker_concurrency=1)


@pytest.fixture
async def user(app):
    async with browser(app) as client:
        assert (await client.post(START)).status_code == 201
        yield client


async def submit(user):
    response = await user.post(REPOS, json=BODY, headers=KEY)
    assert response.status_code == 202
    return response.json()


def take(app):
    with app.state.transaction() as db:
        return ops.claim(db, app.state.settings, 2)


async def fetch(client, **kwargs):
    entries = [blob("main.py"), blob(".env")]
    async with mock_client(client.settings, fixture(entries), []) as upstream:
        return await retrieve(upstream, **kwargs)


def worker(app, download=fetch):
    return Worker(app.state.transaction, Mock(), app.state.settings,
                  github=GitHubSettings(_env_file=None, github_token=None), fetch=download, index_sources=False)


async def test_auth(app):
    async with browser(app) as c:
        check_error(await c.post(REPOS, json=BODY), 401, "SESSION_REQUIRED")
        c.cookies.set("wave_session", "a"*43)
        check_error(await c.post(REPOS, json=BODY), 401, "SESSION_REQUIRED")
        check_error(await c.post(REPOS, json=BODY, headers={"Origin": "https://invalid.example"}),
                    403, "INVALID_ORIGIN")


async def test_production_denied(engine):
    origin = "https://wave.example"
    prod = api(engine, app_env="production", cors_allowed_origins=[origin], proxy_secret="x"*40)
    async with browser(prod, origin, **{"X-Wave-Proxy": "x"*40}) as c:
        await c.post(START)
        check_error(await c.post(REPOS, json=BODY), 403, "LIVE_ACCESS_REQUIRED")


async def test_admission(user, app):
    check_error(await user.post(REPOS, json={"url": "https://github.com@evil.invalid/a/b"}), 400, "INVALID_GITHUB_URL")
    check_error(await user.post(REPOS, json=BODY | {"workspace_id": str(uuid4())}), 422, "VALIDATION_ERROR")
    row = await submit(user)
    assert await submit(user) == row
    assert (await user.post(REPOS, json={"url": "https://github.com/test-org/sample"})).json() == row
    other = {"url": "https://github.com/example/other"}
    check_error(await user.post(REPOS, json=other, headers=KEY), 409, "IDEMPOTENCY_CONFLICT")
    check_error(await user.post(REPOS, json=other), 409, "JOB_ALREADY_ACTIVE")
    assert len((await user.get(REPOS)).json()["items"]) == 1
    assert (await user.get(JOBS + row["job_id"])).json()["stage"] == "queued"


async def test_limits(app, user):
    app.state.settings.ingestion_global_per_hour = 1
    row = await submit(user)
    async with browser(app) as b:
        await b.post(START)
        check_error(await b.post(REPOS, json=BODY), 429, "QUOTA_EXHAUSTED")
        assert not (await b.get(REPOS)).json()["items"]
    await worker(app).process(take(app))
    app.state.settings.ingestion_global_per_hour = 2
    app.state.settings.ingestion_workspace_per_hour = 1
    check_error(await user.post(REPOS + "/" + row["repository_id"] + "/reindex"), 429, "QUOTA_EXHAUSTED")


async def test_claim_renew_recover_fence(user, app):
    await submit(user)
    first = take(app)
    assert take(app) is None
    with app.state.transaction() as db:
        ops.report(db, first, "inspecting_tree", ("main", COMMIT, TREE))
        ops.renew(db, first, 120)
        row = db.get(Job, first.job)
        assert jobs.as_utc(row.lease_until) > jobs.utcnow() + timedelta(seconds=100)
        row.lease_until = jobs.utcnow() - timedelta(seconds=1)
    second = take(app)
    assert second.token != first.token and second.pinned == ("main", COMMIT, TREE)
    with app.state.transaction() as db, pytest.raises(ops.LostLease):
        ops.persist(db, first, None)
    await worker(app).process(second)
    with app.state.transaction() as db:
        assert db.get(Job, first.job).status == "succeeded"
        assert len(db.scalars(select(SourceFile)).all()) == 1


async def test_success_and_reindex(user, app):
    row = await submit(user)
    w = worker(app)
    ticket = take(app)
    await w.process(ticket)
    await w.process(ticket)
    repo = REPOS + "/" + row["repository_id"]
    result = (await user.get(JOBS + row["job_id"])).json()
    assert result["status"] == "succeeded"
    assert result["progress"] == {"completed": 1, "total": 1, "unit": "files"}
    first = (await user.get(repo)).json()
    assert first["coverage"]["exclusion_reasons"] == {"sensitive_path": 1}
    assert first["active_snapshot"]["commit_sha"] == COMMIT
    assert first["active_snapshot"]["semantic_indexed"] is False
    with app.state.transaction() as db:
        file = db.scalars(select(SourceFile)).one()
        assert file.sanitized_text.encode() == TEXT and file.blob_sha == blob("main.py")["sha"]
        assert file.sanitized and not file.modified and file.line_count == 2
    second = await user.post(repo + "/reindex", headers=KEY)
    assert second.status_code == 202 and second.json()["snapshot_id"] != row["snapshot_id"]
    assert (await user.post(repo + "/reindex", headers=KEY)).json() == second.json()
    assert (await user.get(repo)).json() == first
    take_ticket = take(app)
    with app.state.transaction() as db:
        ops.fail(db, take_ticket, "RATE_LIMITED", 2, 91)
    assert (await user.get(repo)).json() == first
    failed = (await user.get(JOBS + second.json()["job_id"])).json()
    assert failed["error"]["details"]["retry_after"] == 91 and take(app) is None
    page = (await user.get(repo + "/snapshots?limit=1")).json()
    assert page["next_cursor"]
    assert len((await user.get(repo + "/snapshots?cursor=" + page["next_cursor"])).json()["items"]) == 1
    third = (await user.post(repo + "/reindex")).json()
    await w.process(take(app))
    assert (await user.get(repo)).json()["active_snapshot"]["id"] == third["snapshot_id"]


async def test_rollback(user, app):
    await submit(user)
    ticket = take(app)
    async with mock_client(GitHubSettings(_env_file=None, github_token=None), fixture(), []) as c:
        data = await retrieve(c)
    with pytest.raises(RuntimeError), app.state.transaction() as db:
        ops.report(db, ticket, "inspecting_tree", ("main", COMMIT, TREE))
        ops.persist(db, ticket, data)
        db.flush()
        raise RuntimeError()
    with app.state.transaction() as db:
        assert not db.scalar(select(SourceFile))
        assert db.scalar(select(Repository)).active_snapshot_id is None
        assert db.get(Job, ticket.job).status == "running"


async def test_retry_deadline_and_budget(user, app):
    await submit(user)
    for i in range(3):
        ticket = take(app)
        with app.state.transaction() as db:
            ops.fail(db, ticket, "GITHUB_TIMEOUT", 2)
        assert take(app) is None
        with app.state.transaction() as db:
            job = db.get(Job, ticket.job)
            assert job.status == ("failed" if i == 2 else "queued")
            job.next_attempt_at = jobs.utcnow() - timedelta(seconds=5)


@pytest.mark.parametrize("code", ["BLOB_INTEGRITY_FAILED", "REPOSITORY_INACCESSIBLE", "REPOSITORY_TOO_LARGE",
                                  "RATE_LIMITED", "UNSUPPORTED_LANGUAGE"])
async def test_permanent_error(user, app, code):
    row = await submit(user)

    async def bad(*args, **kwargs):
        raise GitHubError(code)

    await worker(app, bad).process(take(app))
    result = (await user.get(JOBS + row["job_id"])).json()
    assert result["status"] == "failed" and not result["error"]["retryable"]
    path = "/api/v1/snapshots/" + row["snapshot_id"]
    assert (await user.get(path)).json()["failure"] == result["error"]
    if code == "REPOSITORY_TOO_LARGE":
        assert "eligible files" in result["error"]["message"]
        async with browser(app) as other:
            await other.post(START)
            assert (await other.get(path)).status_code == 404
    assert take(app) is None


async def test_delete_during_download(user, app):
    row = await submit(user)
    ticket = take(app)
    repo = REPOS + "/" + row["repository_id"]
    async with browser(app) as b:
        await b.post(START)
        assert (await b.delete(repo)).status_code == 404
        assert (await b.get(repo + "/snapshots")).status_code == 404
        assert (await b.get(JOBS + row["job_id"])).status_code == 404
    assert (await user.delete(repo)).status_code == 202
    assert (await user.get(repo)).status_code == (await user.get(JOBS + row["job_id"])).status_code == 404
    with app.state.transaction() as db, pytest.raises(ops.LostLease):
        ops.report(db, ticket, "persisting_source")
    await worker(app).process(take(app))
    with app.state.transaction() as db:
        assert not db.scalar(select(Repository)) and not db.scalar(select(Snapshot))


async def test_expiry_cleanup(user, app):
    await submit(user)
    with app.state.transaction() as db:
        db.scalar(select(Workspace)).expires_at = jobs.utcnow() - timedelta(seconds=1)
    with app.state.transaction() as db:
        ops.expire(db)
    assert (await user.get(ME)).status_code == 401
    ticket = take(app)
    assert ticket.kind == "cleanup"
    await worker(app).process(ticket)
    with app.state.transaction() as db:
        assert not db.scalar(select(Workspace)) and not db.scalar(select(Job))


async def test_purge_retry_and_vector_scope(user, app, local, embeddings, monkeypatch):
    row = await submit(user)
    ticket = take(app)
    w = worker(app)
    await w.process(ticket)
    store = VectorStore(local, embeddings)
    store.initialize()
    w.storage.vectors = store
    scope = Scope(workspace_id=ticket.workspace, repository_id=UUID(row["repository_id"]),
                  snapshot_id=UUID(row["snapshot_id"]))
    points = [q.PointStruct(id=str(uuid4()), vector=[1.0]*384, payload=scope.model_dump(mode="json") | META | extra)
              for extra in ({}, {"snapshot_id": str(uuid4())}, {"workspace_id": str(uuid4())})]
    client = store._connect()
    client.upsert(store.collection, points=points)
    with app.state.transaction() as db, pytest.raises(LookupError):
        store.purge_snapshot(db, scope.workspace_id, scope.repository_id, scope.snapshot_id)
    await user.delete(REPOS + "/" + row["repository_id"])
    cleanup = take(app)
    with monkeypatch.context() as m:
        m.setattr(ops, "finish", Mock(side_effect=OperationalError("private", {}, Exception())))
        await w.process(cleanup)
    with app.state.transaction() as db:
        assert db.scalar(select(SourceFile)) and db.get(Job, cleanup.job).status == "queued"
        db.get(Job, cleanup.job).next_attempt_at = jobs.utcnow() - timedelta(seconds=1)
    await w.process(take(app))
    assert client.count(store.collection).count == 2
    assert not client.count(store.collection, count_filter=scope.filter()).count
    store.close()
    with app.state.transaction() as db:
        assert not db.scalar(select(SourceFile))


async def test_interrupted_budget_exhaustion(app, user):
    await submit(user)
    for _ in range(3):
        claim = take(app)
        with app.state.transaction() as db:
            db.get(Job, claim.job).lease_until = jobs.utcnow() - timedelta(seconds=1)
    assert take(app) is None
    with app.state.transaction() as db:
        assert db.get(Job, claim.job).status == db.scalar(select(Snapshot)).status == "failed"


async def test_vector_unavailable(app, user):
    row = await submit(user)
    w = worker(app)
    await w.process(take(app))
    await user.delete(REPOS + "/" + row["repository_id"])
    w.storage.vectors.purge_snapshot.side_effect = RuntimeError("offline")
    ticket = take(app)
    await w.process(ticket)
    with app.state.transaction() as db:
        assert db.scalar(select(SourceFile)) is not None
        assert db.scalar(select(Repository)).deleted_at
        assert db.get(Job, ticket.job).stage == "retry_wait"


async def test_global_running_cap(app, user):
    await submit(user)
    async with browser(app) as other:
        await other.post(START)
        await submit(other)
        first = take(app)
        assert take(app) is None
        app.state.settings.worker_concurrency = 2
        second = take(app)
        assert first.workspace != second.workspace and first.job != second.job


async def test_shutdown(user, app):
    await submit(user)
    done = asyncio.Event()

    async def task(client, **kwargs):
        data = await fetch(client, **kwargs)
        done.set()
        return data

    async with worker(app, task) as w:
        await asyncio.wait_for(done.wait(), timeout=5)
    assert w.dispatcher.done() and not w.active
    with app.state.transaction() as db:
        assert db.scalar(select(Job)).status == "succeeded"
