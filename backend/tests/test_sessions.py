"""Offline API tests. SQLite is a disposable test double for PostgreSQL."""
from contextlib import contextmanager
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import JSON, MetaData, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.errors import ApiError
from app.database.models import Base, Job, Repository, Snapshot, SourceFile, Workspace
from app.main import create_app
from app.services import jobs, sessions

ORIGIN = "http://127.0.0.1:8000"
START = "/api/v1/sessions"
ME = START + "/me"
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    metadata = MetaData()
    for table in Base.metadata.sorted_tables:
        copy = table.to_metadata(metadata)
        for column in copy.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()
        for index in copy.indexes:
            index.dialect_options["sqlite"]["where"] = index.dialect_options["postgresql"]["where"]
    metadata.create_all(engine)
    yield engine
    engine.dispose()


def api(engine, **kwargs):
    app = create_app(Settings(_env_file=None, **kwargs))

    @contextmanager
    def local_db():
        with Session(engine) as db, db.begin():
            yield db

    app.state.transaction = local_db
    return app


def browser(app, origin=ORIGIN, **headers):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=origin,
                             headers={"Origin": origin, **headers})


def check_error(response, status, code):
    assert response.status_code == status
    error = response.json()["error"]
    assert set(error) == {"code", "message", "retryable", "details", "request_id"}
    assert error["code"] == code
    UUID(error["request_id"])


async def test_session_and_refresh(engine):
    async with browser(api(engine)) as client:
        response = await client.post(START)
        assert response.status_code == 201
        assert set(response.json()) == {"workspace_id", "expires_at"}
        assert response.headers["cache-control"] == "no-store"
        cookie = response.headers["set-cookie"].lower()
        assert all(value in cookie for value in ("httponly", "samesite=lax", "max-age=86400"))
        token = client.cookies["wave_session"]
        assert token not in response.text
        with Session(engine) as db, db.begin():
            row = db.get(Workspace, UUID(response.json()["workspace_id"]))
            assert row.session_hash == sessions.digest(token) and row.session_hash != token
            assert row.expires_at - row.last_seen_at == timedelta(hours=24)
            row.last_seen_at -= timedelta(hours=23)
            row.expires_at -= timedelta(hours=23)
        me = await client.get(ME)
        assert me.json()["workspace_id"] == response.json()["workspace_id"]
        assert me.json()["live_enabled"] is False
        with Session(engine) as db:
            row = db.scalar(select(Workspace))
            assert row.expires_at - row.last_seen_at == timedelta(hours=24)
            assert jobs.as_utc(row.expires_at) > jobs.utcnow() + timedelta(hours=23)


@pytest.mark.parametrize("token", [None, "invalid", "a"*43])
async def test_bad_credentials(engine, token):
    async with browser(api(engine)) as client:
        if token:
            client.cookies.set("wave_session", token)
        check_error(await client.get(ME), 401, "SESSION_REQUIRED")


@pytest.mark.parametrize("field", ["last_seen_at", "expires_at"])
async def test_expiration(engine, field):
    async with browser(api(engine)) as client:
        await client.post(START)
        with Session(engine) as db, db.begin():
            row = db.scalar(select(Workspace))
            setattr(row, field, jobs.utcnow() - timedelta(hours=25))
        check_error(await client.get(ME), 401, "SESSION_EXPIRED")
        with Session(engine) as db:
            assert db.scalar(select(Workspace)).deleted_at
            assert db.scalar(select(Job)).type == "cleanup"
        check_error(await client.get(ME), 401, "SESSION_REQUIRED")


async def test_revocation_fences_job_and_replay(engine):
    async with browser(api(engine)) as client:
        wid = UUID((await client.post(START)).json()["workspace_id"])
        token = client.cookies["wave_session"]
        with Session(engine) as db, db.begin():
            job = jobs.create_job(db, wid, "index")
            jobs.transition(db, wid, job.id, "queued", "running")
            jid = job.id
        response = await client.delete(ME)
        assert response.status_code == 202 and "wave_session" not in client.cookies
        with Session(engine) as db:
            assert db.get(Workspace, wid).deleted_at
            assert db.get(Job, jid).status == "failed" and db.get(Job, jid).lease_owner is None
            cleanup = db.get(Job, UUID(response.json()["job_id"]))
            assert cleanup.type == "cleanup" and cleanup.status == "queued"
        client.cookies.set("wave_session", token)
        check_error(await client.get(ME), 401, "SESSION_REQUIRED")


async def test_scoped_resources(engine):
    app = api(engine)
    async with browser(app) as owner, browser(app) as other:
        wid = UUID((await owner.post(START)).json()["workspace_id"])
        await other.post(START)
        with Session(engine) as db, db.begin():
            repo = Repository(workspace_id=wid, owner="example", name="synthetic")
            db.add(repo)
            db.flush()
            snap = Snapshot(workspace_id=wid, repository_id=repo.id, branch="main",
                            commit_sha="a"*40, embedding_version="synthetic", status="ready")
            db.add(snap)
            db.flush()
            repo.active_snapshot_id = snap.id
            db.add(SourceFile(snapshot_id=snap.id, language="Python", path="example.py",
                              sanitized_text="private-content", content_hash="abc", line_count=1, parse_status="pending"))
            job = jobs.create_job(db, wid, "index", snap.id, inputs={"key": "private-content"})
            paths = [f"/api/v1/repositories/{repo.id}", f"/api/v1/snapshots/{snap.id}", f"/api/v1/jobs/{job.id}"]
        for path in paths:
            response = await owner.get(path)
            assert response.status_code == 200 and "private-content" not in response.text
            check_error(await other.get(path, headers={"X-Workspace-ID": str(wid)},
                                        params={"workspace_id": wid}), 404, "RESOURCE_NOT_FOUND")
        assert response.json()["status"] == "queued" and response.json()["progress"] is None
        with Session(engine) as db, db.begin():
            db.scalar(select(Repository)).deleted_at = jobs.utcnow()
        for path in paths:
            check_error(await owner.get(path), 404, "RESOURCE_NOT_FOUND")


async def test_jobs(engine):
    async with browser(api(engine)) as client:
        wid = UUID((await client.post(START)).json()["workspace_id"])
        with Session(engine) as db, db.begin():
            job = jobs.create_job(db, wid, "index")
            with pytest.raises(ApiError, match="JOB_ALREADY_ACTIVE"):
                jobs.create_job(db, wid, "another")
            with pytest.raises(ValueError):
                jobs.transition(db, wid, job.id, "queued", "succeeded")
            jobs.transition(db, wid, job.id, "queued", "running")
            with pytest.raises(ValueError):
                jobs.transition(db, wid, job.id, "queued", "running")
            with pytest.raises(ValueError):
                jobs.transition(db, wid, job.id, "running", "failed", lease="wrong")
            jobs.transition(db, wid, job.id, "running", "succeeded", lease=job.lease_owner,
                            result={"type": "snapshot", "id": str(uuid4())})
            jid = job.id
            jobs.create_job(db, wid, "another")
        response = await client.get(f"/api/v1/jobs/{jid}")
        assert response.json()["result"]["type"] == "snapshot"


async def test_origin_and_validation(engine):
    async with browser(api(engine)) as client:
        bad = {"Origin": "https://untrusted.example"}
        check_error(await client.post(START, headers=bad), 403, "INVALID_ORIGIN")
        check_error(await client.post(START, json={"workspace_id": "private"}), 422, "VALIDATION_ERROR")
        await client.post(START)
        check_error(await client.delete(ME, headers=bad), 403, "INVALID_ORIGIN")
        check_error(await client.get("/api/v1/jobs/private-detail"), 422, "VALIDATION_ERROR")
        response = await client.post(START+"/unlock", json={"access_code": "secret", "extra": 1})
        check_error(response, 422, "VALIDATION_ERROR")
        assert "secret" not in response.text
        check_error(await client.post(START+"/unlock", json={"access_code": "secret"}), 403, "LIVE_ACCESS_REQUIRED")
        del client.headers["origin"]
        check_error(await client.delete(ME), 403, "INVALID_ORIGIN")
        assert (await client.get(ME)).status_code == 200


async def test_rate_limit(engine):
    async with browser(api(engine, session_requests_per_ip=1)) as client:
        await client.post(START)
        response = await client.post(START)
        check_error(response, 429, "RATE_LIMITED")
        assert response.headers["retry-after"] == "60"


async def test_production_proxy_cors_and_secure_cookie(engine):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production", cors_allowed_origins=["*"])
    origin = "https://wave.example"
    app = api(engine, app_env="production", cors_allowed_origins=[origin], proxy_secret="x"*40)
    async with browser(app, origin) as client:
        check_error(await client.post(START), 403, "INVALID_ORIGIN")
        client.headers["X-Wave-Proxy"] = "x"*40
        response = await client.post(START)
        assert response.status_code == 201
        assert "Secure" in response.headers["set-cookie"] and "__Host-wave_session" in client.cookies
        assert response.headers["access-control-allow-origin"] == origin
        assert (await client.get(ME)).status_code == 200
        assert (await client.get("/docs")).status_code == 404
        denied = await client.get(ME, headers={"Origin": "https://other.example"})
        assert "access-control-allow-origin" not in denied.headers


async def test_swagger_local_assets(engine):
    async with browser(api(engine)) as client:
        page = await client.get("/docs")
        assert page.status_code == 200 and "cdn.jsdelivr" not in page.text
        for url in ["/docs/swagger-ui-bundle.js", "/docs/swagger-ui.css", "/openapi.json"]:
            assert (await client.get(url)).status_code == 200


async def test_failed_lookup_does_not_extend_session(engine):
    async with browser(api(engine)) as client:
        wid = UUID((await client.post(START)).json()["workspace_id"])
        with Session(engine) as db:
            expires = db.get(Workspace, wid).expires_at
        check_error(await client.get(f"/api/v1/jobs/{uuid4()}"), 404, "RESOURCE_NOT_FOUND")
        with Session(engine) as db:
            assert db.get(Workspace, wid).expires_at == expires


async def test_storage_failure_redacted(engine):
    from sqlalchemy.exc import OperationalError

    def unavailable():
        raise OperationalError("synthetic-private", {}, RuntimeError("private-details"))

    app = api(engine)
    app.state.transaction = unavailable
    async with browser(app) as client:
        response = await client.post(START)
        check_error(response, 503, "STORAGE_UNAVAILABLE")
        assert "private" not in response.text and "set-cookie" not in response.headers
        assert (await client.get("/health")).status_code == 200


async def test_global_limit_for_trusted_proxy(engine):
    origin = "https://wave.example"
    app = api(engine, app_env="production", cors_allowed_origins=[origin], proxy_secret="x"*40,
              session_requests_per_ip=1, session_requests_global=2)
    async with browser(app, origin, **{"X-Wave-Proxy": "x"*40}) as client:
        for address in ("192.0.2.1", "192.0.2.2"):
            assert (await client.post(START, headers={"X-Wave-Client-IP": address})).status_code == 201
        check_error(await client.post(START, headers={"X-Wave-Client-IP": "192.0.2.3"}),
                    429, "RATE_LIMITED")
