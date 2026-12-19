"""Run only via npm run integration. Real Neon and local indexing, simulated external transports."""
import asyncio
import json
import logging
import os
import secrets
import sys
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
import uvicorn
from groq import AsyncGroq
from sqlalchemy import select, text
from starlette.responses import Response

from backend.app.core.config import GitHubSettings, ProviderSettings, Settings
from backend.app.database.models import AIUsage, Base, Workspace
from backend.app.database.postgres import transaction
from backend.app.ingestion_smoke import empty
from backend.app.main import create_app, storage
from backend.app.providers.adapters import GroqProvider
from backend.app.providers.base import Budget, Policy, ProviderError
from backend.app.services import (
    chat,
    fixes,
    learning,
    pytest_generation,
    sessions,
    specialists,
)
from backend.app.services.live import charge
from backend.app.services.worker import Worker

from .artifact_smoke import MockCases
from .evaluate_retrieval import check, fixture_fetch, isolated
from .fix_smoke import MockFix
from .fixture_git import pin
from .persistent_patch import github
from .persistent_review import FixtureProvider
from .review_smoke import COMMIT


@contextmanager
def isolated_queue(app):
    # An existing development worker can claim any job in public. Keep every test
    # transaction, including LangGraph, in this run's private schema.
    name = "wave_check_" + uuid4().hex
    engine = storage.engine
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {name}"))
        conn.execute(text(f"SET LOCAL search_path TO {name}"))
        Base.metadata.create_all(conn, checkfirst=False)
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            conn.execute(text(f"CREATE TABLE {table} (LIKE public.{table} INCLUDING ALL)"))

    @contextmanager
    def scoped():
        with transaction(engine) as db:
            db.execute(text(f"SET LOCAL search_path TO {name}"))
            yield db

    app.state.transaction = scoped
    try:
        yield
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {name} CASCADE"))
        print("Removed private verification schema", flush=True)


async def main():
    key = os.environ.pop("WAVE_FIXTURE_KEY")
    code = os.environ.pop("WAVE_FIXTURE_CODE")
    config = Settings(_env_file=None, app_env="development", live_ai_enabled=True,
                      demo_access_code=code, worker_poll_seconds=0.7, worker_concurrency=1,
                      workspace_daily_request_limit=7, workspace_daily_token_limit=10752,
                      cors_allowed_origins=["http://127.0.0.1:5183"])
    cfg = ProviderSettings(_env_file=None, llm_provider="groq", llm_model="openai/gpt-oss-120b",
                           llm_api_key=secrets.token_hex(20), embedding_provider="fastembed",
                           embedding_model="BAAI/bge-small-en-v1.5", embedding_dimension=384,
                           llm_max_output_tokens=384, llm_max_context_tokens=1536,
                           llm_daily_request_limit=7, llm_daily_token_limit=10752)
    with patch("backend.app.services.live.ProviderSettings", return_value=cfg):
        app = create_app(config)
    storage.check_postgres()
    commit, tree, files = pin("specialists")
    check(commit == COMMIT, "Fixture changed")
    ids = []
    account = "groq"
    start = sessions.create_session
    team = FixtureProvider()
    calls = []


    def track(db):
        row, token = start(db)
        ids.append(row.id)
        return row, token

    async def respond(request):
        data = json.loads(request.content)
        name = data["response_format"]["json_schema"]["name"]
        prompt = data["messages"][-1]["content"]
        calls.append(name)
        print("Simulated", name, flush=True)
        if name == chat.Answer.__name__:
            sources = json.loads(prompt)["source"]
            number = next(int(i) for i, (_, text) in sources.items() if "parse_integer" in text)
            value = chat.Answer(answer="The function converts text to an integer.", ids=[number])
        elif name == "Lessons":
            value = learning.Lessons(lessons=[learning.Lesson(category=t["category"],
                concept="Dynamic evaluation can execute untrusted input.",
                exercise="Replace dynamic evaluation with a literal parser.",
                objective="Recognize the boundary between data and code.") for t in json.loads(prompt)])
        else:
            types = {s.__name__: (team, s) for s in specialists.SCHEMA.values()}
            types.update(Replacement=(MockFix(), fixes.Replacement), WireCases=(MockCases(), pytest_generation.WireCases))
            model, schema = types[name]
            value = (await model.structured(prompt, schema, system="")).value
        return httpx.Response(200, json={"id": "fixture", "object": "chat.completion", "created": 1,
            "model": cfg.llm_model, "choices": [{"index": 0, "finish_reason": "stop",
                "message": {"role": "assistant", "content": value.model_dump_json()}}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 10, "total_tokens": 100}})

    app.state.freshness_transport = httpx.MockTransport(github)

    @app.middleware("http")
    async def protect(request, call_next):
        if not secrets.compare_digest(request.headers.get("x-fixture", ""), key):
            return Response(status_code=403)
        return await call_next(request)

    @asynccontextmanager
    async def lifespan(app):
        with isolated_queue(app), isolated() as (_, local), TemporaryDirectory() as tmp, patch.object(sessions, "create_session", track):
            async with AsyncGroq(api_key=cfg.llm_api_key.get_secret_value(), max_retries=0,
                                 http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond))) as client:
                model = GroqProvider(client, cfg, Policy(Budget(Path(tmp), "groq", 7, 10752, 1536), 20, 0))
                app.state.access.budget = model.policy.budget
                worker = Worker(app.state.transaction, local, config, scope=ids, fetch=fixture_fetch(commit, tree, files),
                                github=GitHubSettings(_env_file=None, github_token=None, max_transient_retries=0),
                                access=app.state.access, model=model)
                def race():
                    try:
                        with worker.transaction() as db:
                            charge(db, worker.access, "race", ("race", "race-session"))
                        return True
                    except ProviderError:
                        return False

                with worker.transaction() as db:
                    db.add(AIUsage(day="race", subject="race", requests=6, tokens=600))
                wins = await asyncio.gather(asyncio.to_thread(race), asyncio.to_thread(race))
                check(sum(wins) == 1, "Concurrent budget")
                print("PASS one concurrent reservation at final slot", flush=True)
                worker.account = account
                async with worker:
                    try:
                        yield
                    finally:
                        with worker.transaction() as db:
                            for wid in ids:
                                row = db.get(Workspace, wid, with_for_update=True)
                                if row and not row.deleted_at:
                                    sessions.revoke(db, row)
                        for _ in range(60):
                            if await worker.call(empty, ids, None):
                                break
                            await asyncio.sleep(1)
                        with worker.transaction() as db:
                            check(empty(db, ids, None), "Cleanup failed")
                            rows = db.scalars(select(AIUsage).where(AIUsage.subject == account)).all()
                            print("Simulated SQL totals", sum(x.requests for x in rows),
                                  sum(x.tokens for x in rows), flush=True)
                            check(not db.scalar(text("SELECT count(*) FROM checkpoints")), "Checkpoint cleanup")
                        print("Scoped cleanup verified", flush=True)

    app.router.lifespan_context = lifespan
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8018, proxy_headers=False,
                                           access_log=False, log_config=None))
    async def stop():
        await asyncio.to_thread(sys.stdin.readline)
        server.should_exit = True
    asyncio.create_task(stop())
    await server.serve()
    storage.close()


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    asyncio.run(main())
