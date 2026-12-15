"""Opt-in two-process Uvicorn QA. Only the sessions created here are eligible for worker claims."""
import argparse
import asyncio
import logging
import multiprocessing as mp
from contextlib import contextmanager
from functools import partial
from time import perf_counter, sleep
from uuid import UUID, uuid4

import httpx
import psutil
import uvicorn
from sqlalchemy import event, select

from . import main
from .core.config import GitHubSettings, VectorSettings
from .database.models import Job, Repository, Snapshot, Workspace
from .database.vectors import Scope
from .github_smoke import URL
from .ingestion_smoke import BASE, REPOS, START, check, compare, empty
from .services import ingestion, sessions
from .services.retrieval import retrieve

ORIGIN = f"http://127.0.0.1:{main.settings.backend_port}"
ME = START + "/me"


def serve(pipe, ids):
    logging.disable(logging.CRITICAL)
    github = GitHubSettings(max_transient_retries=0)
    github.github_max_requests = min(20, github.github_max_requests)
    observed = []
    counts = []

    @event.listens_for(main.storage.engine, "checkout")
    def measure(*_):
        counts.append(main.storage.engine.pool.checkedout())

    async def capture(client, **kwargs):
        if observed or (client.owner, client.name) != ("pypa", "sampleproject"):
            raise RuntimeError("Unexpected retrieval")
        try:
            result = await retrieve(client, **kwargs)
            observed.append(result)
            return result
        finally:
            print(client.usage, flush=True)

    # Only the QA child has this scoped worker. All routes, SQL and GitHub requests are real.
    main.Worker = partial(main.Worker, scope=ids, github=github, fetch=capture)
    server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=main.settings.backend_port,
                                           proxy_headers=False, access_log=False, log_config=None))

    def verify(scope):
        with main.app.state.transaction() as db:
            compare(db, scope, observed[0])
            snapshot = db.get(Snapshot, scope.snapshot_id)
            check(all(snapshot.coverage_json.get(k) == v for k, v in observed[0].coverage.model_dump().items()),
                  "coverage")

    async def run():
        task = asyncio.create_task(server.serve())
        while not server.started and not task.done():
            await asyncio.sleep(.02)
        if not server.started:
            await task
            raise RuntimeError("Server failed to bind")
        pipe.send("ready")
        try:
            while not task.done():
                if pipe.poll():
                    command = pipe.recv()
                    if command == "stop":
                        break
                    await asyncio.to_thread(verify, command)
                    pipe.send(True)
                await asyncio.sleep(.05)
        finally:
            server.should_exit = True
            await task
            print("Retrievals", len(observed), "peak pool checkouts", max(counts, default=0), flush=True)

    asyncio.run(run())


@contextmanager
def server(ids):
    ctx = mp.get_context("spawn")
    pipe, child = ctx.Pipe()
    process = ctx.Process(target=serve, args=(child, tuple(ids)))
    start = perf_counter()
    process.start()
    child.close()
    try:
        check(pipe.poll(45) and pipe.recv() == "ready", "Uvicorn startup")
        print("spawn to listening ms", round(1000*(perf_counter()-start)), flush=True)
        yield pipe, psutil.Process(process.pid)
    finally:
        stop = perf_counter()
        if process.is_alive():
            pipe.send("stop")
        process.join(45)
        pipe.close()
        if process.is_alive():
            process.terminate()
            process.join()
        check(process.exitcode == 0, "clean Uvicorn exit")
        print("shutdown ms", round(1000*(perf_counter()-stop)), flush=True)


def timed(response, expected=200):
    check(response.status_code == expected, f"{response.request.method} HTTP {expected}")
    print("response ms", round(response.elapsed.total_seconds()*1000, 1), flush=True)
    return response.json()


def poll(client, jid, process):
    deadline = perf_counter() + 210
    samples = []
    while perf_counter() < deadline:
        response = client.get(BASE + "/jobs/" + jid)
        response.raise_for_status()
        job = response.json()
        print(job["status"], job["stage"], job["progress"], flush=True)
        samples.append(process.memory_info().rss / 2**20)
        if job["status"] not in ("queued", "running"):
            if job["error"]:
                print(job["error"]["code"])
            check(job["status"] == "succeeded", "job completed")
            print("poll RSS MiB min/max", round(min(samples), 1), round(max(samples), 1))
            return job
        sleep(2)
    raise TimeoutError()


def fallback(ids, sid):
    # Only needed if the HTTP test itself fails before revocation.
    for wid in ids:
        with main.app.state.transaction() as db:
            row = db.scalar(select(Workspace).where(Workspace.id == wid).with_for_update())
            if not row:
                continue
            if not row.deleted_at:
                sessions.revoke(db, row)
        with main.app.state.transaction() as db:
            ticket = ingestion.claim(db, main.settings, 0, [wid])
        if ticket and ticket.kind == "cleanup":
            with main.app.state.transaction() as db:
                ingestion.purge(db, ticket, main.storage)
    with main.app.state.transaction() as db:
        check(empty(db, ids, sid), "temporary records absent")


def run(ids):
    opts = dict(base_url=ORIGIN, headers={"Origin": ORIGIN}, timeout=30, trust_env=False)
    key = {"Idempotency-Key": str(uuid4())}
    with httpx.Client(**opts) as a, httpx.Client(**opts) as b:
        with server([]):
            check(timed(a.get("/health")) == {"status": "ok"}, "health")
            check(timed(a.get("/ready"))["status"] == "ready", "readiness")
            schema = a.get("/openapi.json").json()
            check(a.get("/docs").is_success and "202" in schema["paths"][REPOS]["post"]["responses"]
                  and schema["paths"][REPOS]["post"]["security"], "Swagger and cookie schema")
            for client in (a, b):
                response = client.post(START)
                ids.append(UUID(timed(response, 201)["workspace_id"]))
                check("httponly" in response.headers["set-cookie"].lower() and
                      client.get(ME).json()["live_enabled"] is False, "session")
            start = perf_counter()
            row = timed(a.post(REPOS, json={"url": URL}, headers=key), 202)
            sid = UUID(row["snapshot_id"])
            scope = Scope(workspace_id=ids[0], repository_id=UUID(row["repository_id"]), snapshot_id=sid)
            check(a.get(BASE + "/jobs/" + row["job_id"]).json()["status"] == "queued", "queued before exit")
        with main.app.state.transaction() as db:
            job = db.get(Job, UUID(row["job_id"]))
            check(job.status == "queued" and job.workspace_id == ids[0] and job.attempts == 0,
                  "durable queued job between processes")
        with server(ids) as (pipe, process):
            check(a.get("/ready").is_success, "reopened storage")
            print("post-start RSS MiB", round(process.memory_info().rss/2**20, 1))
            result = poll(a, row["job_id"], process)
            print("submission to observed completion including restart s", round(perf_counter()-start, 2))
            check(result["result"]["id"] == str(sid), "result snapshot")
            repo = REPOS + "/" + row["repository_id"]
            snap = BASE + "/snapshots/" + str(sid)
            check(a.get(REPOS).json()["items"] == [a.get(repo).json()], "repository listing")
            snapshot = a.get(snap).json()
            check(snapshot["status"] == "ingested" and not snapshot["semantic_indexed"]
                  and len(snapshot["tree"]) == snapshot["coverage"]["included"]
                  and a.get(repo + "/snapshots").json()["items"][0]["commit_sha"] == snapshot["commit_sha"],
                  "snapshot and retained paths")
            pipe.send(scope)
            check(pipe.poll(40) and pipe.recv(), "independent Neon comparison")
            check(a.post(REPOS, json={"url": URL}, headers=key).json() == row and
                  a.post(REPOS, json={"url": URL+".git"}).json()["job_id"] == row["job_id"], "duplicate receipts")
            with main.app.state.transaction() as db:
                check(db.scalars(select(Job.id).where(Job.workspace_id == ids[0])).all() == [UUID(row["job_id"])]
                      and db.get(Snapshot, sid).commit_sha == snapshot["commit_sha"], "single job and API commit")
            for path in (repo, snap, BASE + "/jobs/" + row["job_id"], repo + "/snapshots"):
                check(b.get(path).status_code == 404, "foreign GET denied")
            check(b.delete(repo).status_code == 404, "foreign DELETE denied")
            cleanup = timed(a.delete(repo), 202)
            check(a.get(repo).status_code == 404, "immediate revocation")
            poll(a, cleanup["job_id"], process)
            with main.app.state.transaction() as db:
                check(db.get(Repository, scope.repository_id) is None and db.get(Snapshot, sid) is None,
                      "physical repository removal")
            check(b.get(ME).is_success, "other workspace intact")
            for client in (a, b):
                check(client.delete(ME).status_code == 202 and client.get(ME).status_code == 401, "revoked")
            deadline = perf_counter() + 120
            while perf_counter() < deadline:
                with main.app.state.transaction() as db:
                    if empty(db, ids, sid):
                        print("idle RSS MiB", round(process.memory_info().rss/2**20, 1), flush=True)
                        return
                sleep(2)
            raise TimeoutError()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.parse_args()
    logging.disable(logging.CRITICAL)
    if main.settings.production or VectorSettings().qdrant_mode != "local":
        raise SystemExit("Local development only")
    ids = []
    try:
        try:
            run(ids)
        finally:
            if ids:
                fallback(ids, None)
    except Exception as exc:
        raise SystemExit(f"HTTP QA failed ({type(exc).__name__}).") from None
    finally:
        main.storage.close()
