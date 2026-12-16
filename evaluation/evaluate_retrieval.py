"""Preliminary dense retrieval evaluation. Only --live sends two fixed fixture questions to Groq."""
import argparse
import asyncio
import hashlib
import json
import logging
import platform
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import UUID

import httpx
from sqlalchemy import JSON, MetaData, create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.app.chat_smoke import controlled_provider
from backend.app.core.config import ROOT, EmbeddingSettings, GitHubSettings, Settings, VectorSettings
from backend.app.database.models import Base, Workspace
from backend.app.database.storage import Storage
from backend.app.database.vectors import META, Scope, VectorStore
from backend.app.main import create_app
from backend.app.services import chat, ingestion, jobs, semantic
from backend.app.services.github import GitHubClient
from backend.app.services.retrieval import retrieve
from backend.app.services.worker import Worker
from .fixture_git import pin

HERE = Path(__file__).parent
BASE = "/api/v1"
LIVE = {"H10", "H12"}
FLOOR = .60


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def spans(question, files):
    targets = set()
    for span in question["relevant_spans"]:
        path = span["file_path"]
        lines = files[path][1].decode().splitlines(keepends=True)
        a, b = span["start_line"], span["end_line"]
        check(1 <= a <= b <= len(lines), "Invalid annotated line")
        targets.add((path, len("".join(lines[:a-1])), len("".join(lines[:b]).rstrip("\r\n"))))
    check(bool(targets) == question["answerable"] == bool(question["expected_claims"]), "Invalid label")
    return targets


def score(targets, ranked):
    """One complete containing chunk per span. No partial credit for overlaps."""
    ranks = [next((i for i, hit in enumerate(ranked, 1) if hit["file_path"] == path
                   and hit["start_offset"] <= a and hit["end_offset"] >= b), None)
             for path, a, b in sorted(targets)]
    found = [r for r in ranks if r]
    return {"ranks": ranks, "recall": len(found)/len(targets) if targets else None,
            "rr": 1/min(found) if found else 0, "hits": len(ranked)}


def summarize(rows, label):
    positive = [r[label] for r in rows if r[label]["ranks"]]
    negative = [r[label] for r in rows if not r[label]["ranks"]]
    return dict(n=len(positive), recall=mean(r["recall"] for r in positive),
                mrr=mean(r["rr"] for r in positive), hit=mean(bool(r["rr"]) for r in positive),
                negative=len(negative), empty_negative=sum(not r["hits"] for r in negative),
                mean_ms=mean(r["ms"] for r in rows))


def fixture_fetch(commit, tree, files):
    blobs = {sha: raw for sha, raw in files.values()}
    entries = [dict(path=k, type="blob", mode="100644", sha=s, size=len(b)) for k, (s, b) in files.items()]

    async def fetch(client, **kwargs):
        url = f"https://github.com/{client.owner}/{client.name}"
        routes = {"": dict(private=False, visibility="public", owner={"login": client.owner}, name=client.name,
                           default_branch="main", size=2, language="Python"),
                  "/branches/main": {"name": "main", "commit": {"sha": commit, "commit": {"tree": {"sha": tree}}}},
                  "/languages": {"Python": sum(len(b) for k, (_, b) in files.items() if k.endswith(".py"))},
                  "/git/trees/"+tree: {"truncated": False, "sha": tree, "tree": entries}}

        def local(request):
            suffix = request.url.path.removeprefix(f"/repos/{client.owner}/{client.name}")
            if suffix.startswith("/git/blobs/"):
                return httpx.Response(200, content=blobs[suffix.split("/")[-1]])
            return httpx.Response(200, json=routes[suffix])

        async with GitHubClient(url, client.settings, transport=httpx.MockTransport(local)) as fake:
            return await retrieve(fake, **kwargs)
    return fetch


@contextmanager
def isolated():
    # Match the offline API suite's SQLite test double. Never open the application database.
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
    with engine.connect() as conn:
        conn.connection.driver_connection.create_function("clock_timestamp", 0, lambda: jobs.utcnow().isoformat(" "))

    @contextmanager
    def transaction():
        with Session(engine) as db, db.begin():
            yield db

    with TemporaryDirectory(dir=ROOT, prefix="tmp-wave-") as folder:
        storage = Storage()
        try:
            storage._vectors = VectorStore(VectorSettings(_env_file=None, qdrant_mode="local",
                qdrant_local_path=Path(folder).relative_to(ROOT)), EmbeddingSettings())
            storage.vectors.initialize()
            app = create_app(Settings(_env_file=None, app_env="development", worker_concurrency=1,
                                      chat_min_score=FLOOR, backend_port=8000))
            app.state.transaction = transaction
            yield app, storage
        finally:
            storage.close()
            engine.dispose()


async def step(worker):
    ticket = await worker.call(ingestion.claim, worker.settings, 0)
    check(ticket, "No eligible job")
    return await worker.process(ticket)


async def chat_run(app, worker, client, scope, rows, files, commit):
    app.state.chat_scope = worker.chat_scope = scope
    async with controlled_provider(2) as (provider, count):
        worker.chat_provider = provider
        for row in rows:
            if row["id"] not in LIVE:
                continue
            before = count()
            response = await client.post(BASE+"/chat", json={"snapshot_id": str(scope.snapshot_id),
                                                             "question": row["question"]})
            check(response.status_code == 202, "Chat admission")
            receipt = response.json()
            timings = await step(worker)
            job = (await client.get(BASE+"/jobs/"+receipt["job_id"])).json()
            row["calls"] = count()-before
            if job["status"] != "succeeded":
                row["error"] = job["error"]["code"]
                break
            msg = (await client.get(BASE+"/conversations/"+receipt["conversation_id"]+"/messages")).json()["items"][-1]
            row.update(timings=timings, answer=msg["answer"], status=msg["grounding_status"], citations=[])
            for ref in msg["citations"]:
                path = ref["file_path"]
                text = files[path][1].decode()
                a, b = ref["start_offset"], ref["end_offset"]
                hit = next((h for h in row["top"] if h["chunk_id"] == ref["chunk_id"]), None)
                valid = bool(hit and hit["file_path"] == path and hit["score"] >= FLOOR
                             and hit["start_offset"] <= a < b <= hit["end_offset"]
                             and text[:a].count("\n")+1 == ref["start_line"]
                             and text[:b].removesuffix("\n").count("\n")+1 == ref["end_line"]
                             and ref["snapshot_id"] == str(scope.snapshot_id) and ref["commit_sha"] == commit)
                row["citations"].append(dict(ref, valid=valid))
        return count()


async def evaluate(app, storage, fixture, live):
    name = fixture["fixture_id"]
    commit, tree, files = pin(name)
    check(commit == fixture["commit_sha"], "Fixture pin changed")
    worker = Worker(app.state.transaction, storage, app.state.settings, fetch=fixture_fetch(commit, tree, files),
                    github=GitHubSettings(_env_file=None, github_token=None))
    origin = "http://127.0.0.1:8000"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=origin,
                                 headers={"Origin": origin}) as client:
        wid = (await client.post(BASE+"/sessions")).json()["workspace_id"]
        res = await client.post(BASE+"/repositories", json={"url": "https://github.com/wave-fixture/"+name})
        check(res.status_code == 202, "Fixture admission")
        data = res.json()
        scope = Scope(workspace_id=wid, snapshot_id=data["snapshot_id"], repository_id=data["repository_id"])
        await step(worker)
        start = perf_counter()
        await step(worker)
        elapsed = round(1000*(perf_counter()-start))
        snap = (await client.get(BASE+"/snapshots/"+str(scope.snapshot_id))).json()
        check(snap["semantic_indexed"] and snap["commit_sha"] == commit, "Unpublished fixture")
        rows = []
        for q in fixture["questions"]:
            gold = spans(q, files)
            start = perf_counter()
            hits = await semantic.search(worker.transaction, storage, scope, q["question"], k=5)
            ms = round(1000*(perf_counter()-start), 2)
            top = [dict(score=h.score, **{key: h.provenance[key] for key in (
                "chunk_id", "file_path", "start_line", "end_line", "start_offset", "end_offset")}) for h in hits]
            rows.append(dict(id=q["id"], question=q["question"], ms=ms, top=top, dense=score(gold, top),
                             filtered=score(gold, [h for h in top if h["score"] >= FLOOR])))
        calls = 0
        if live and name == "held_out":
            calls = await chat_run(app, worker, client, scope, rows, files, commit)
        check((await client.delete(BASE+"/sessions/me")).status_code == 202, "Revocation")
        await step(worker)
        with worker.transaction() as db:
            check(not db.scalar(select(Workspace)) and not storage.vectors.count_chunks(scope), "Cleanup")
        return dict(name=name, commit=commit, indexing_ms=elapsed, coverage=snap["coverage"],
                    dense=summarize(rows, "dense"), filtered=summarize(rows, "filtered"), calls=calls, rows=rows)


async def main(live, output):
    annotations = (HERE/"ground_truth.json").read_bytes().replace(b"\r\n", b"\n")
    if live:
        check(hashlib.sha256(annotations).hexdigest() ==
              "77c2f4b26235e6c8806b983d93c359d2a5d8cc510ff9706472251e88a93792bd", "Unapproved live questions")
    report = dict(start=datetime.now(timezone.utc).isoformat(), runtime=platform.platform(), python=sys.version,
                  versions={p: version(p) for p in ("fastembed", "qdrant-client", "groq", "onnxruntime", "tokenizers")},
                  annotation_hash=hashlib.sha256(annotations).hexdigest(), preliminary=True, live=live,
                  system_hash=hashlib.sha256(chat.SYSTEM.encode()).hexdigest(), model=META, threshold=FLOOR,
                  chunker=semantic.chunking.VERSION, fixtures=[])
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf8") as stream:
        try:
            with isolated() as (app, storage):
                for fixture in json.loads(annotations):
                    result = await evaluate(app, storage, fixture, live)
                    report["fixtures"].append(result)
                    print(result["name"], result["indexing_ms"], result["dense"], result["filtered"], result["calls"])
                    for row in result["rows"]:
                        if "calls" in row:
                            print({k: v for k, v in row.items() if k != "top"})
        except Exception as exc:
            report["error"] = type(exc).__name__
            raise
        finally:
            json.dump(report, stream, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    options = parser.parse_args()
    logging.disable(logging.CRITICAL)
    asyncio.run(main(options.live, options.output))
