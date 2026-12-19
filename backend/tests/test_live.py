"""Controlled access never needs external network calls."""
import secrets
from datetime import timedelta
from types import SimpleNamespace

import pytest
from app.core.config import Settings
from app.core.errors import ApiError
from app.database.models import AIUsage
from app.providers.base import ProviderError
from app.services import jobs, live, sessions
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_sessions import ME, START, anyio_backend, api, browser  # noqa: F401
from test_sessions import engine as database_fixture

engine = database_fixture


def limits(**kwargs):
    return SimpleNamespace(**({"llm_model": "openai/gpt-oss-120b", "llm_max_context_tokens": 1536,
                               "llm_max_output_tokens": 384, "llm_daily_request_limit": 3,
                               "llm_daily_token_limit": 4608} | kwargs))


def settings():
    return Settings(_env_file=None, live_ai_enabled=True, demo_access_code=secrets.token_hex(24),
                    workspace_daily_request_limit=2, workspace_daily_token_limit=2000)


@pytest.mark.parametrize("field", ["llm_max_output_tokens", "llm_max_context_tokens", "llm_daily_request_limit",
                                   "llm_daily_token_limit"])
def test_missing_caps_fail_closed(field):
    with pytest.raises(ValueError):
        live.Access(settings(), limits(**{field: None}))


@pytest.mark.anyio
async def test_unlock_is_workspace_only_and_rate_limited(engine, monkeypatch):
    config = settings()
    monkeypatch.setattr(live, "ProviderSettings", limits)
    app = api(engine, live_ai_enabled=True, demo_access_code=config.demo_access_code,
              workspace_daily_request_limit=2, workspace_daily_token_limit=2000, session_requests_per_ip=2)
    async with browser(app) as owner, browser(app) as other:
        for client in (owner, other):
            assert (await client.post(START)).status_code == 201
        path = START + "/unlock"
        assert (await owner.post(path, json={"access_code": "incorrect"})).status_code == 403
        code = config.demo_access_code.get_secret_value()
        response = await owner.post(path, json={"access_code": code})
        assert response.status_code == 200 and response.json()["live_enabled"] and code not in response.text
        assert not (await other.get(ME)).json()["live_enabled"]
        assert (await other.get(ME)).json()["ai_requests_remaining"] is None
        assert (await other.post(path, json={"access_code": code})).status_code == 429
        app.state.settings.live_ai_enabled = False
        assert not (await owner.get(ME)).json()["live_enabled"]


def test_expiration_and_kill_switch(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(live, "ROOT", tmp_path)
    access = live.Access(settings(), limits())
    with Session(engine) as db:
        workspace, _ = sessions.create_session(db)
        access.unlock(workspace, access.settings.demo_access_code)
        assert access.allowed(workspace)
        workspace.live_until = jobs.utcnow() - timedelta(seconds=1)
        assert not access.allowed(workspace)
        (tmp_path / ".ai-disabled").touch()
        with pytest.raises(ApiError):
            access.unlock(workspace, SecretStr(access.settings.demo_access_code.get_secret_value()))


def test_workspace_rolls_back_global_and_unknown_cost_is_retained(engine):
    access = live.Access(settings(), limits())
    def attempt(wid, delta=None):
        with Session(engine) as db, db.begin():
            live.charge(db, access, "today", ("global", wid), delta)
    attempt("a")
    with pytest.raises(ProviderError):
        attempt("a")
    attempt("a", 100 - live.SLOT)
    attempt("a")
    attempt("b")
    with pytest.raises(ProviderError):
        attempt("c")
    with Session(engine) as db:
        row = db.get(AIUsage, ("today", "global"))
        assert (row.requests, row.tokens) == (3, 3172)
        assert not db.scalar(select(AIUsage).where(AIUsage.subject == "c"))


def test_budget_visibility_combines_ledgers(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(live, "ROOT", tmp_path)
    access = live.Access(settings(), limits())
    with Session(engine) as db, db.begin():
        workspace, _ = sessions.create_session(db)
        day = jobs.utcnow().date().isoformat()
        assert access.remaining(db, workspace.id) == 1
        keys = live.subjects_for("groq", day, workspace.id)
        live.charge(db, access, day, keys)
        db.flush()
        assert access.remaining(db, workspace.id) == 0
        live.charge(db, access, day, keys, 100 - live.SLOT)
        assert access.remaining(db, workspace.id) == 1
        for _ in range(3):
            access.budget.reserve()
        assert access.remaining(db, workspace.id) == 0


@pytest.mark.anyio
@pytest.mark.parametrize("expired", [True, False])
async def test_production_import_requires_current_grant(engine, monkeypatch, tmp_path, expired):
    monkeypatch.setattr(live, "ROOT", tmp_path)
    monkeypatch.setattr(live, "ProviderSettings", limits)
    origin = "https://wave.example"
    code = secrets.token_hex(24)
    app = api(engine, app_env="production", cors_allowed_origins=[origin], proxy_secret="x"*40,
              live_ai_enabled=True, demo_access_code=code,
              workspace_daily_request_limit=2, workspace_daily_token_limit=2000)
    async with browser(app, origin, **{"X-Wave-Proxy": "x"*40}) as client:
        await client.post(START)
        assert not (await client.get(ME)).json()["ingestion_allowed"]
        grant = await client.post(START + "/unlock", json={"access_code": code})
        assert grant.json()["ingestion_allowed"]
        receipt = await client.post("/api/v1/repositories", json={"url": "https://github.com/example/demo"})
        assert receipt.status_code == 202
        if expired:
            (tmp_path / ".ai-disabled").touch()
        with Session(engine) as db, db.begin():
            ticket = live.ingestion.claim(db, app.state.settings, 2, access=app.state.access)
            assert (ticket is None) == expired


def test_global_token_ceiling(engine):
    access = live.Access(settings(), limits(llm_daily_token_limit=1600))
    with Session(engine) as db, db.begin():
        live.charge(db, access, "today", ("global", "a"))
    with pytest.raises(ProviderError), Session(engine) as db, db.begin():
        live.charge(db, access, "today", ("global", "b"))
