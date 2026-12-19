"""One supervised dispatcher per application, with a PostgreSQL-wide running cap."""
import asyncio
import logging

from sqlalchemy.exc import SQLAlchemyError

from ..core.config import GitHubSettings
from ..core.errors import ApiError
from ..providers.base import ProviderError
from . import ingestion as ops
from .github import GitHubClient, GitHubError
from .retrieval import retrieve

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, transaction, storage, settings, *, scope=None, github=None, fetch=retrieve, index_sources=True,
                 chat_scope=None, chat_provider=None, review_team=None, fix_scope=None, fix_provider=None,
                 artifact_scope=None, artifact_provider=None, access=None, model=None):
        self.access, self.model = access, model
        self.account = "groq"
        self.transaction = transaction
        self.storage = storage
        self.settings = settings
        self.scope = scope
        self.github = github or GitHubSettings()
        self.retries = self.github.max_transient_retries
        # One retry budget at job level. Never multiply it by transport retries.
        self.github = self.github.model_copy(update={"max_transient_retries": 0})
        self.fetch = fetch
        self.review_team = review_team
        self.artifact_scope, self.artifact_provider = artifact_scope, artifact_provider
        self.fix_scope, self.fix_provider = fix_scope, fix_provider
        self.chat_scope = chat_scope
        self.chat_provider = chat_provider
        self.index_sources = index_sources
        self.stop = asyncio.Event()
        self.active = set()

    async def __aenter__(self):
        self.dispatcher = asyncio.create_task(self.run())
        return self

    async def __aexit__(self, *_):
        self.stop.set()
        await self.dispatcher
        if self.active:
            _, pending = await asyncio.wait(self.active, timeout=5)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    async def call(self, fn, *args, **kwargs):
        def execute():
            with self.transaction() as db:
                return fn(db, *args, **kwargs)
        # Cancelling an await does not stop its thread. Drain its bounded SQL
        # transaction before closing the shared engine or local vector client.
        task = asyncio.create_task(asyncio.to_thread(execute))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)
            raise

    async def run(self):
        while not self.stop.is_set():
            try:
                await self.call(ops.expire, self.scope)
                while not self.stop.is_set() and len(self.active) < self.settings.worker_concurrency:
                    ticket = await self.call(ops.claim, self.settings, self.retries, self.scope, self.access)
                    if not ticket:
                        break
                    task = asyncio.create_task(self.process(ticket))
                    self.active.add(task)
                    task.add_done_callback(self.active.discard)
            except Exception:  # noqa: BLE001 - keep the dispatcher alive across transient storage faults
                log.warning("Worker polling unavailable. Retrying on next poll.")
            try:
                await asyncio.wait_for(self.stop.wait(), self.settings.worker_poll_seconds)
            except TimeoutError:
                pass

    async def heartbeat(self, ticket):
        seconds = self.settings.worker_lease_seconds
        while True:
            await asyncio.sleep(seconds / 3)
            await self.call(ops.renew, ticket, seconds)

    async def download(self, ticket):
        async def report(*args):
            await self.call(ops.report, ticket, *args)
        async with GitHubClient(ticket.url, self.github) as client:
            data = await self.fetch(client, progress=report, pinned=ticket.pinned)
        await report("persisting_source", None, 0, len(data.files))
        return data

    async def leased(self, ticket, operation):
        heartbeat = asyncio.create_task(self.heartbeat(ticket))
        work = asyncio.create_task(operation)
        try:
            done, _ = await asyncio.wait((heartbeat, work), return_when=asyncio.FIRST_COMPLETED)
            if heartbeat in done:
                heartbeat.result()
            return work.result()
        finally:
            heartbeat.cancel()
            work.cancel()
            await asyncio.gather(heartbeat, work, return_exceptions=True)

    async def process(self, ticket):
        artifact_reason = None
        try:
            runner = self
            if self.access and self.model and ticket.kind in ("chat", "review", "fix", "tests", "roadmap"):
                from .live import bind
                runner = await bind(self, ticket)
            if ticket.kind == "ingest":
                data = await self.leased(ticket, self.download(ticket))
                await self.call(ops.persist, ticket, data, index_sources=self.index_sources)
            elif ticket.kind in ("tests", "roadmap"):
                from . import artifacts
                async with asyncio.timeout(120):
                    await self.leased(ticket, artifacts.run(runner, ticket))
            elif ticket.kind == "fix":
                from . import patches
                async with asyncio.timeout(180):
                    await self.leased(ticket, patches.run(runner, ticket))
            elif ticket.kind == "review":
                from . import review_jobs
                async with asyncio.timeout(240):
                    await self.leased(ticket, review_jobs.run(runner, ticket))
            elif ticket.kind == "chat":
                from . import chat
                async with asyncio.timeout(90):
                    return await self.leased(ticket, chat.run(runner, ticket))
            elif ticket.kind == "index":
                from . import semantic
                if ticket.discard:
                    await self.call(semantic.discard, ticket, self.storage)
                else:
                    async with asyncio.timeout(600):
                        await self.leased(ticket, semantic.build(self, ticket))
            else:
                await self.call(ops.purge, ticket, self.storage)
            return
        except ops.LostLease:
            return
        except GitHubError as exc:
            code, delay = exc.code, exc.retry_after
        except ProviderError as exc:
            code, delay = "EMBEDDING_FAILED", None
            if ticket.kind == "tests" and str(exc) == "invalid_structured_response":
                artifact_reason = "invalid_structured_response"
                code = "VALIDATION_ERROR"
            elif ticket.kind in ("chat", "fix", "tests", "roadmap"):
                code = {"rate_limited": "RATE_LIMITED", "access_revoked": "LIVE_ACCESS_REQUIRED",
                        "daily_budget_exhausted": "QUOTA_EXHAUSTED"}.get(
                    str(exc), "PROVIDER_UNAVAILABLE")
        except LookupError:
            code = "INVALID_EVIDENCE" if ticket.kind == "review" else (
                "INTERNAL_ERROR" if ticket.kind == "ingest" else "STORAGE_UNAVAILABLE")
            delay = None
        except (ValueError, ApiError) as exc:
            code, delay = ("INVALID_INPUT" if ticket.kind == "index" else "INTERNAL_ERROR"), None
            if ticket.kind in ("tests", "roadmap"):
                code = "VALIDATION_ERROR"
            if ticket.kind in ("chat", "fix", "tests", "roadmap") and isinstance(exc, ApiError) and exc.code == "LIVE_ACCESS_REQUIRED":
                code = exc.code
        except Exception as exc:  # noqa: BLE001 - job boundary must persist a sanitized terminal error
            storage = isinstance(exc, SQLAlchemyError) or ticket.kind != "ingest"
            code, delay = ("STORAGE_UNAVAILABLE" if storage else "INTERNAL_ERROR"), None
        try:
            if ticket.kind in ("tests", "roadmap"):
                from . import artifacts
                await self.call(lambda db: artifacts.fail(db, ops.fence(db, ticket), code, artifact_reason))
            elif ticket.kind == "fix":
                from . import patches
                await self.call(lambda db: patches.failed(db, ops.fence(db, ticket), code))
            elif ticket.kind == "review":
                from . import review_jobs
                await self.call(review_jobs.fail, ticket, self.retries, code)
            elif ticket.kind == "chat":
                from . import chat
                await self.call(chat.fail, ticket, code)
            elif ticket.kind == "index":
                from . import semantic
                await self.call(semantic.failed, ticket, self.retries, code)
            else:
                await self.call(ops.fail, ticket, code, self.retries, delay)
        except ops.LostLease:
            pass
        except Exception:  # noqa: BLE001 - leave failed writes fenced for lease recovery
            log.warning("Could not record job failure. Recovery will use lease expiration.")
