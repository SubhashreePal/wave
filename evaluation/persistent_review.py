"""Opt-in Neon verification. No remote generation, GitHub traffic or unscoped job claims."""
import argparse
import asyncio
import json
import logging
from types import SimpleNamespace
from uuid import UUID

import httpx
from sqlalchemy import select

from backend.app.core.config import GitHubSettings, Settings
from backend.app.database.models import Review, ReviewFinding
from backend.app.database.vectors import Scope
from backend.app.ingestion_smoke import empty
from backend.app.main import create_app, storage
from backend.app.providers.base import Result
from backend.app.services import ingestion
from backend.app.services.specialists import SCHEMA, Specialists
from backend.app.services.worker import Worker
from .evaluate_retrieval import BASE, check, fixture_fetch, isolated
from .fixture_git import pin
from .review_smoke import COMMIT


class FixtureProvider:
    model = "openai/gpt-oss-120b"
    policy = SimpleNamespace(retries=0)
    client = SimpleNamespace(max_retries=0)

    def __init__(self):
        self.calls = set()

    def prompt_bytes(self, schema, system):
        return 250

    async def structured(self, prompt, schema, *, system):
        role = next(r for r in SCHEMA if SCHEMA[r] == schema)
        check(role not in self.calls, "Repeated specialist")
        self.calls.add(role)
        symbol, quote, title, cause, impact, remedy = {
            "bug": ("mean", "sum(values) / len(values)", "Empty input", "Zero divisor", "Exception", "Guard length"),
            "security": ("parse_user_input", "eval(text)", "Unsafe eval", "Text evaluated as code",
                         "Potential code execution", "Use a constrained parser"),
            "quality": ("normalize_label", "first.strip().lower()", "Repeated normalization",
                        "Same operations twice", "Extra work", "Normalize once"),
        }[role]
        key = next(k for k, item in json.loads(prompt).items() if item[3] == symbol)
        row = dict(id=key, quote=quote, kind="potential", title=title, cause=cause,
                   severity={"bug": "medium", "quality": "low", "security": "high"}[role],
                   confidence="medium", impact=impact, fix=remedy)
        return Result(schema(**{next(iter(schema.model_fields)): [row]}), None, 1)


async def verify(local, *, patch_check=None, artifact_check=None):
    settings = Settings(worker_concurrency=1, worker_lease_seconds=120)
    check(not settings.production, "Development only")
    storage.check_postgres()
    app = create_app(settings)
    commit, tree, files = pin("specialists")
    check(commit == COMMIT, "Changed fixture")
    origin = f"http://127.0.0.1:{settings.backend_port}"
    options = dict(transport=httpx.ASGITransport(app=app), base_url=origin, headers={"Origin": origin})
    ids = []
    threads = []
    scope = None
    worker = Worker(app.state.transaction, local, settings, scope=ids, fetch=fixture_fetch(commit, tree, files),
                    github=GitHubSettings(_env_file=None, github_token=None, max_transient_retries=0))

    async def step(kind):
        ticket = await worker.call(ingestion.claim, settings, 0, ids)
        check(ticket and ticket.kind == kind, "Unexpected job: " + kind)
        await worker.process(ticket)

    async with httpx.AsyncClient(**options) as owner, httpx.AsyncClient(**options) as foreign:
        try:
            for client in (owner, foreign):
                session = await client.post(BASE+"/sessions")
                ids.append(UUID(session.json()["workspace_id"]))
            submitted = await owner.post(BASE+"/repositories", json={"url": "https://github.com/wave-fixture/specialists"})
            data = submitted.json()
            scope = Scope(workspace_id=ids[0], snapshot_id=data["snapshot_id"], repository_id=data["repository_id"])
            await step("ingest")
            await step("index")
            provider = FixtureProvider()
            worker.review_team = Specialists(scope, local, provider)
            url = BASE + "/reviews"
            params = dict(headers={"Idempotency-Key": "fixture-1"}, json={"snapshot_id": str(scope.snapshot_id)})
            response = await owner.post(url, **params)
            check(response.status_code == 202, "Review admission")
            row = response.json()
            check((await owner.post(url, **params)).json() == row, "Duplicate receipt")
            path = url + "/" + row["review_id"]
            await step("review")
            job = (await owner.get(BASE+"/jobs/"+row["job_id"])).json()
            report = (await owner.get(path)).json()
            print("Job", job["status"], job["progress"], "summary", report["summary"],
                  "coverage", report["coverage"], "warnings", report["warnings"], flush=True)
            check(job["status"] == report["status"] == "partial" and job["result"]["id"] == row["review_id"],
                  "Partial job and report")
            check(report["commit_sha"] == commit and report["summary"]["observations"] == 4
                  and report["findings_count"] == 3 and len(provider.calls) == 3, "Persisted report")
            check((await owner.get(url)).json()["items"] == [report], "Listing")
            items = (await owner.get(path+"/findings")).json()["items"]
            print("Findings", [(f["priority"], f["category"], f["file_path"], f["start_line"],
                                f["static_rule_ids"], len(f["provenance"])) for f in items], flush=True)
            check([f["category"] for f in items] == ["security", "bug", "quality"] and
                  items[0]["static_rule_ids"] == ["B307"] and len(items[0]["provenance"]) == 2, "Consolidation")
            check((await owner.get(path+"/findings?category=security&severity=high")).json()["items"] == items[:1],
                  "Filtering")
            for link in (path, path+"/findings", BASE+"/jobs/"+row["job_id"]):
                check((await foreign.get(link)).status_code == 404, "Foreign read")
            print("PASS three mocked calls, scoped reads, listing, filtering, idempotency")
            if artifact_check:
                await artifact_check(app, worker, step, scope, owner, foreign, items[0])
            if patch_check:
                await patch_check(app, worker, step, scope, owner, foreign, items[0], threads)
        finally:
            for client in (owner, foreign)[:len(ids)]:
                response = await client.delete(BASE+"/sessions/me")
                check(response.status_code == 202, "Revocation")
                await step("cleanup")
            sid = scope.snapshot_id if scope else None
            with worker.transaction() as db:
                check(empty(db, ids, sid), "Workspace cleanup")
                if patch_check:
                    from sqlalchemy import text
                    from backend.app.database.models import Patch
                    check(not db.scalar(select(Patch.id).where(Patch.snapshot_id == sid)), "Patch cleanup")
                    for thread in threads:
                        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
                            check(not db.scalar(text(f"SELECT 1 FROM {table} WHERE thread_id=:t LIMIT 1"),
                                                {"t": thread}), "Checkpoint cleanup")
                from backend.app.database.models import GeneratedTest, Roadmap
                for model in (Review, ReviewFinding, GeneratedTest, Roadmap):
                    check(not db.scalar(select(model.id).where(model.snapshot_id == sid)), "Review cleanup")
            check(not scope or not local.vectors.count_chunks(scope), "Vector cleanup")
            print("PASS temporary SQL and vector cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--neon", required=True, action="store_true")
    parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        with isolated() as (_, local):
            asyncio.run(verify(local))
    except Exception as exc:
        raise SystemExit(f"Neon review check failed: {type(exc).__name__}") from None
    finally:
        storage.close()
