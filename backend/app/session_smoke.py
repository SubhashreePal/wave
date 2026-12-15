"""Explicit ASGI requests against Neon. No user records are selected for cleanup."""
import argparse
import asyncio
from contextlib import contextmanager
from datetime import timedelta
from uuid import UUID

import httpx
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .core.config import Settings
from .core.errors import ApiError
from .database.models import Job, Repository, Snapshot, Workspace
from .main import create_app, storage
from .services import jobs, sessions

START = "/api/v1/sessions"
ME = START + "/me"


def verify(condition, label):
    if not condition:
        raise RuntimeError("Verification failed")
    print("PASS", label)


async def run():
    config = Settings()
    if config.production:
        raise RuntimeError("Development only")
    app = create_app(config)
    origin = f"http://127.0.0.1:{config.backend_port}"
    clients = dict(transport=httpx.ASGITransport(app=app), base_url=origin, headers={"Origin": origin})
    with storage.engine.connect() as conn:
        outer = conn.begin()
        try:
            conn.execute(text("SET LOCAL statement_timeout = '10s'"))

            @contextmanager
            def savepoint():
                with Session(conn, join_transaction_mode="create_savepoint") as db, db.begin():
                    yield db

            app.state.transaction = savepoint
            async with httpx.AsyncClient(**clients) as a, httpx.AsyncClient(**clients) as b:
                first, second = await a.post(START), await b.post(START)
                verify(first.status_code == second.status_code == 201, "two independent sessions")
                wid, other = [UUID(r.json()["workspace_id"]) for r in (first, second)]
                token = a.cookies["wave_session"]
                with savepoint() as db:
                    workspace = db.get(Workspace, wid)
                    verify(workspace.session_hash == sessions.digest(token) and token not in first.text,
                           "digest at rest, no credential in JSON")
                    workspace.last_seen_at -= timedelta(hours=23)
                    workspace.expires_at -= timedelta(hours=23)
                    repo = Repository(workspace_id=wid, owner="synthetic", name="session-check")
                    db.add(repo)
                    db.flush()
                    snap = Snapshot(workspace_id=wid, repository_id=repo.id, branch="fixture",
                                    commit_sha="a" * 40, embedding_version="synthetic")
                    db.add(snap)
                    db.flush()
                    job = jobs.create_job(db, wid, "index", snap.id)
                    rid, sid, jid = repo.id, snap.id, job.id
                    try:
                        jobs.create_job(db, wid, "index", snap.id)
                    except ApiError as exc:
                        verify(exc.code == "JOB_ALREADY_ACTIVE", "duplicate admission rejected")
                    else:
                        raise RuntimeError("Duplicate admission")
                    jobs.transition(db, wid, jid, "queued", "running", stage="synthetic")
                    try:
                        jobs.transition(db, wid, jid, "queued", "running")
                    except ValueError:
                        print("PASS stale transition rejected")
                    else:
                        raise RuntimeError("Stale transition accepted")

                verify((await a.get(ME)).status_code == 200, "cookie authentication")
                with savepoint() as db:
                    row = db.get(Workspace, wid)
                    verify(row.expires_at - row.last_seen_at == timedelta(hours=24)
                           and row.expires_at > jobs.utcnow() + timedelta(hours=23), "24-hour sliding expiry")
                for resource, identifier in (("repositories", rid), ("snapshots", sid), ("jobs", jid)):
                    path = f"/api/v1/{resource}/{identifier}"
                    owned = await a.get(path)
                    denied = await b.get(path, params={"workspace_id": wid})
                    verify(owned.status_code == 200 and denied.status_code == 404
                           and denied.json()["error"]["code"] == "RESOURCE_NOT_FOUND", resource + " isolation")
                verify(owned.json()["status"] == "running" and "lease_owner" not in owned.json(),
                       "job projection")
                bad = await a.delete(ME, headers={"Origin": "https://invalid.example"})
                verify(bad.status_code == 403, "CSRF denial")
                deleted = await a.delete(ME)
                verify(deleted.status_code == 202 and "wave_session" not in a.cookies, "cookie cleared")
                a.cookies.set("wave_session", token)
                verify((await a.get(ME)).status_code == 401, "revoked cookie denied")
                with savepoint() as db:
                    cleanup = db.get(Job, UUID(deleted.json()["job_id"]))
                    old = db.get(Job, jid)
                    verify(cleanup.status == "queued" and cleanup.type == "cleanup"
                           and old.status == "failed" and old.lease_owner is None, "cleanup queued, lease fenced")
                    db.get(Workspace, other).expires_at = jobs.utcnow() - timedelta(seconds=1)
                expired = await b.get(ME)
                verify(expired.status_code == 401 and expired.json()["error"]["code"] == "SESSION_EXPIRED",
                       "expiration denied")
                with savepoint() as db:
                    verify(db.get(Workspace, other).deleted_at is not None and
                           db.scalar(select(Job.type).where(Job.workspace_id == other)) == "cleanup",
                           "expiry tombstone and cleanup")
        finally:
            outer.rollback()
        verify(conn.scalar(select(Workspace.id).where(Workspace.id.in_([wid, other]))) is None,
               "rollback removed both test workspaces and dependent records")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.parse_args()
    try:
        asyncio.run(run())
    except Exception as exc:
        raise SystemExit(f"Session smoke failed ({type(exc).__name__}).") from None
    finally:
        storage.close()
