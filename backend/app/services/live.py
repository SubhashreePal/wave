"""Server-only AI grants, job-scoped provider binding and UTC usage reservations."""
import hashlib
import secrets
from contextlib import asynccontextmanager
from copy import copy
from datetime import timedelta
from pathlib import Path

import httpx
from groq import AsyncGroq
from sqlalchemy import text

from ..core.config import ROOT, ProviderSettings
from ..core.errors import ApiError
from ..database.models import AIUsage, Workspace
from ..providers.adapters import GroqProvider
from ..providers.base import Budget, Policy, ProviderError
from . import artifacts, ingestion, jobs
from .specialists import Specialists

SLOT = 1536


class Access:
    def __init__(self, settings, provider):
        self.settings = settings
        self.provider = provider
        code = settings.demo_access_code
        if (not code or not 16 <= len(code.get_secret_value().strip()) <= 256
                or not settings.workspace_daily_request_limit or not settings.workspace_daily_token_limit
                or provider.llm_model != "openai/gpt-oss-120b"
                or not all((provider.llm_daily_request_limit, provider.llm_daily_token_limit,
                            provider.llm_max_context_tokens, provider.llm_max_output_tokens))
                or min(settings.workspace_daily_token_limit, provider.llm_daily_token_limit) < SLOT):
            raise ValueError("Live AI requires a strong demo code and explicit workspace, provider and token limits")
        self.requests = provider.llm_daily_request_limit
        self.tokens = provider.llm_daily_token_limit
        self.budget = Budget(Path(ROOT) / ".provider-usage", "groq", min(6, self.requests), min(9216, self.tokens), SLOT)

    def remaining(self, db, workspace):
        day = jobs.as_utc(ingestion.now(db)).date().isoformat()
        slots = self.budget.remaining(day)
        limits = [(self.requests, self.tokens), (self.settings.workspace_daily_request_limit,
                                                self.settings.workspace_daily_token_limit)]
        for key, (requests, tokens) in zip(subjects_for("groq", day, workspace), limits, strict=True):
            row = db.get(AIUsage, (day, key))
            slots = min(slots, requests - (row.requests if row else 0),
                        (tokens - (row.tokens if row else 0)) // SLOT)
        return max(0, slots)

    def enabled(self):
        # An operator can stop new calls without waiting for a restart.
        return self.settings.live_ai_enabled and not (ROOT / ".ai-disabled").exists()

    def unlock(self, workspace, supplied):
        def digest(secret):
            return hashlib.sha256(secret.get_secret_value().encode()).digest()

        if not self.enabled() or not secrets.compare_digest(digest(supplied), digest(self.settings.demo_access_code)):
            raise ApiError("LIVE_ACCESS_REQUIRED")
        workspace.live_until = min(jobs.as_utc(workspace.expires_at), jobs.utcnow() + timedelta(hours=1))
        workspace.live_enabled = True

    def allowed(self, workspace):
        now = jobs.utcnow()
        return bool(self.enabled() and workspace.live_enabled and not workspace.deleted_at
                    and workspace.live_until and jobs.as_utc(workspace.live_until) > now
                    and jobs.as_utc(workspace.expires_at) > now)


def configured(settings):
    if not settings.live_ai_enabled:
        return None
    try:
        return Access(settings, ProviderSettings())
    except ValueError:
        raise ValueError("Check live access code, model and required AI limits") from None


@asynccontextmanager
async def provider(access):
    if not access:
        yield None
        return
    cfg = access.provider
    budget = access.budget
    async with AsyncGroq(api_key=cfg.llm_api_key.get_secret_value(), base_url="https://api.groq.com",
                         timeout=cfg.provider_timeout_seconds, max_retries=0,
                         http_client=httpx.AsyncClient(trust_env=False, follow_redirects=False)) as client:
        model = GroqProvider(client, cfg, Policy(budget, cfg.provider_timeout_seconds, 0))
        model.output = min(384, model.output)
        yield model


def authorize(db, ticket, access):
    job = ingestion.fence(db, ticket)
    workspace = db.get(Workspace, ticket.workspace)
    if not access.allowed(workspace) or (ticket.kind == "review" and not job.input_json.get("live")):
        return None
    return artifacts.scope_for(db, ticket.workspace, job.snapshot_id)


def charge(db, access, day, subjects, delta=None):
    # Serialize global and workspace rows including first-use inserts, with no network I/O under lock.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(8735403)"))
    limits = [(access.requests, access.tokens), (access.settings.workspace_daily_request_limit,
                                               access.settings.workspace_daily_token_limit)]
    for subject, (requests, tokens) in zip(subjects, limits, strict=True):
        row = db.get(AIUsage, (day, subject), populate_existing=True)
        if delta is not None:
            row.tokens += delta
            continue
        if row is None:
            row = AIUsage(day=day, subject=subject, requests=0, tokens=0)
            db.add(row)
        if row.requests >= requests or row.tokens + SLOT > tokens:
            raise ProviderError("daily_budget_exhausted")
        row.requests += 1
        row.tokens += SLOT


def subjects_for(account, day, workspace):
    return account, account + ":" + hashlib.sha256(f"{day}:{workspace}".encode()).hexdigest()


def reserve(db, ticket, access, scope, role, account):
    if authorize(db, ticket, access) != scope:
        raise ProviderError("access_revoked")
    job = ingestion.fence(db, ticket)
    spent = job.input_json.get("attempted_roles", [])
    if role in spent:
        raise ProviderError("duplicate_attempt")
    day = jobs.as_utc(ingestion.now(db)).date().isoformat()
    if not access.budget.remaining(day):
        raise ProviderError("daily_budget_exhausted")
    subjects = subjects_for(account, day, ticket.workspace)
    charge(db, access, day, subjects)
    job.input_json = {**job.input_json, "attempted_roles": [*spent, role]}
    return day, subjects


class Metered:
    """Only structured generation is exposed. Missing usage or interrupted calls retain the full reservation."""
    def __init__(self, worker, ticket, scope):
        self.worker, self.ticket, self.scope = worker, ticket, scope
        model = worker.model
        self.model, self.client, self.policy = model.model, model.client, model.policy
        self.prompt_bytes = model.prompt_bytes

    async def structured(self, prompt, schema, *, system):
        worker = self.worker
        day, keys = await worker.call(reserve, self.ticket, worker.access, self.scope,
                                      schema.__name__, worker.account)
        if not worker.access.enabled():
            raise ProviderError("access_revoked")
        result = await worker.model.structured(prompt, schema, system=system)
        if result.tokens is not None:
            await worker.call(charge, worker.access, day, keys, result.tokens - SLOT)
        return result


async def bind(worker, ticket):
    """Never put one job's permissions on the shared dispatcher."""
    scope = await worker.call(authorize, ticket, worker.access)
    if not scope:
        return worker
    local = copy(worker)
    metered = Metered(worker, ticket, scope)
    if ticket.kind == "review":
        local.review_team = Specialists(scope, worker.storage, metered)
    elif ticket.kind == "chat":
        local.chat_scope, local.chat_provider = scope, metered
    elif ticket.kind == "fix":
        local.fix_scope, local.fix_provider = scope, metered
    else:
        local.artifact_scope, local.artifact_provider = scope, metered
    return local
