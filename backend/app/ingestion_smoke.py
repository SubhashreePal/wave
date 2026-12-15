"""Explicit, scoped GitHub + Neon + Qdrant integration. Stop the local server first."""
import argparse
import asyncio
import hashlib
import logging
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select

from .core.config import GitHubSettings, Settings, VectorSettings
from .database.models import IdempotencyKey, IngestionUsage, Job, Repository, Snapshot, SourceFile, Workspace
from .database.vectors import Scope
from .github_smoke import URL
from .main import create_app, storage
from .services.retrieval import retrieve
from .services.worker import Worker
from .services.source_policy import source_lines

BASE = "/api/v1"
REPOS = BASE + "/repositories"
START = BASE + "/sessions"


def check(ok, label):
    if not ok:
        raise RuntimeError(label)
    print("PASS", label, flush=True)


async def poll(client, jid):
    async with asyncio.timeout(210):
        while True:
            response = await client.get(BASE + "/jobs/" + jid)
            response.raise_for_status()
            row = response.json()
            print(row["status"], row["stage"], row["progress"], flush=True)
            if row["status"] not in ("running", "queued"):
                if row["error"]:
                    print(row["error"]["code"], row["error"]["details"])
                check(row["status"] == "succeeded", "job completion")
                return row
            await asyncio.sleep(2)


def compare(db, scope, data):
    snap = db.get(Snapshot, scope.snapshot_id)
    files = db.scalars(select(SourceFile).where(SourceFile.snapshot_id == snap.id)).all()
    check(snap.commit_sha == data.metadata.commit_sha and snap.tree_sha == data.metadata.tree_sha
          and snap.status == "ingested", "pinned commit and tree")
    expected = {f.path: (f.content_hash, f.line_count, f.blob_sha, f.modified) for f in data.files}
    actual = {f.path: (f.content_hash, f.line_count, f.blob_sha, f.modified) for f in files}
    check(expected == actual and len(files) == data.coverage.included and all(
        f.sanitized and hashlib.sha256(f.sanitized_text.encode()).hexdigest() == f.content_hash
        and source_lines(f.sanitized_text) == f.line_count for f in files), "stored hashes, lines and provenance")
    print(snap.commit_sha, snap.coverage_json, flush=True)


def empty(db, ids, sid):
    for model in (Workspace, Repository, Snapshot, Job, IdempotencyKey, IngestionUsage):
        column = Workspace.id if model is Workspace else (
            IngestionUsage.scope if model is IngestionUsage else model.workspace_id)
        keys = [str(w) for w in ids] if model is IngestionUsage else ids
        if db.scalar(select(column).where(column.in_(keys)).limit(1)):
            return False
    return sid is None or db.scalar(select(SourceFile.id).where(SourceFile.snapshot_id == sid)) is None


async def run():
    settings = Settings(worker_poll_seconds=2, worker_concurrency=1)
    if settings.production or VectorSettings().qdrant_mode != "local":
        raise RuntimeError("Local development only")
    storage.check_postgres()
    storage.vectors.check()
    app = create_app(settings)
    origin = f"http://127.0.0.1:{settings.backend_port}"
    options = dict(transport=httpx.ASGITransport(app=app), base_url=origin, headers={"Origin": origin})
    github = GitHubSettings(max_transient_retries=0)
    github.github_max_requests = min(20, github.github_max_requests)
    observed = []

    async def capture(client, **kwargs):
        try:
            result = await retrieve(client, **kwargs)
            observed.append(result)
            return result
        finally:
            print(client.usage, flush=True)

    ids = []
    sid = None
    async with httpx.AsyncClient(**options) as a, httpx.AsyncClient(**options) as b:
        worker = Worker(app.state.transaction, storage, settings, scope=ids, github=github, fetch=capture)
        async with worker:
            try:
                for client in (a, b):
                    session = await client.post(START)
                    session.raise_for_status()
                    ids.append(UUID(session.json()["workspace_id"]))
                submitted = await a.post(REPOS, json={"url": URL}, headers={"Idempotency-Key": str(uuid4())})
                check(submitted.status_code == 202, "accepted")
                row = submitted.json()
                sid = UUID(row["snapshot_id"])
                scope = Scope(workspace_id=ids[0], repository_id=UUID(row["repository_id"]), snapshot_id=sid)
                repo = REPOS + "/" + row["repository_id"]
                snap = BASE + "/snapshots/" + str(sid)
                result = await poll(a, row["job_id"])
                check(result["result"]["id"] == str(sid), "authorized result")
                check((await a.get(repo)).json()["active_snapshot"]["id"] == str(sid) and
                      (await a.get(snap)).json()["commit_sha"] == observed[0].metadata.commit_sha, "API snapshot")
                await worker.call(compare, scope, observed[0])
                for path in (repo, snap, BASE + "/jobs/" + row["job_id"]):
                    check((await b.get(path)).status_code == 404, "foreign read hidden")
                removed = await a.delete(repo)
                check(removed.status_code == 202 and (await a.get(repo)).status_code == 404, "logical deletion")
                await poll(a, removed.json()["job_id"])
                check((await b.get(START + "/me")).status_code == 200, "other session intact")
                check(storage.vectors._connect().count(storage.vectors.collection,
                      count_filter=scope.filter(), exact=True).count == 0, "no scoped Qdrant records")
                with app.state.transaction() as db:
                    check(db.get(Repository, scope.repository_id) is None and db.get(Snapshot, sid) is None
                          and db.scalar(select(SourceFile.id).where(SourceFile.snapshot_id == sid)) is None,
                          "repository, snapshot and source removed")
            finally:
                for client in (a, b)[:len(ids)]:
                    response = await client.delete(START + "/me")
                    if response.status_code != 202:
                        print("Revocation failed", response.status_code)
                async with asyncio.timeout(100):
                    while not await worker.call(empty, ids, sid):
                        await asyncio.sleep(2)
                print("PASS synthetic workspace cleanup", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true")
    parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(run())
    except Exception as exc:
        raise SystemExit(f"Live verification failed ({type(exc).__name__}).") from None
    finally:
        storage.close()
