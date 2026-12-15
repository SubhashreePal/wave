"""One supervised dispatcher per application, with a PostgreSQL-wide running cap."""
import asyncio
import logging

from sqlalchemy.exc import SQLAlchemyError

from ..core.config import GitHubSettings
from . import ingestion as ops
from .github import GitHubClient, GitHubError
from .retrieval import retrieve

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, transaction, storage, settings, *, scope=None, github=None, fetch=retrieve):
        self.transaction = transaction
        self.storage = storage
        self.settings = settings
        self.scope = scope
        self.github = github or GitHubSettings()
        self.retries = self.github.max_transient_retries
        # One retry budget at job level. Never multiply it by transport retries.
        self.github = self.github.model_copy(update={"max_transient_retries": 0})
        self.fetch = fetch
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

    async def call(self, fn, *args):
        def execute():
            with self.transaction() as db:
                return fn(db, *args)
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
                    ticket = await self.call(ops.claim, self.settings, self.retries, self.scope)
                    if not ticket:
                        break
                    task = asyncio.create_task(self.process(ticket))
                    self.active.add(task)
                    task.add_done_callback(self.active.discard)
            except Exception:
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

    async def ingest(self, ticket):
        heartbeat = asyncio.create_task(self.heartbeat(ticket))
        download = asyncio.create_task(self.download(ticket))
        try:
            done, _ = await asyncio.wait((heartbeat, download), return_when=asyncio.FIRST_COMPLETED)
            if heartbeat in done:
                heartbeat.result()
            data = download.result()
        finally:
            heartbeat.cancel()
            download.cancel()
            await asyncio.gather(heartbeat, download, return_exceptions=True)
        await self.call(ops.persist, ticket, data)

    async def process(self, ticket):
        try:
            if ticket.kind == "ingest":
                await self.ingest(ticket)
            else:
                await self.call(ops.purge, ticket, self.storage)
            return
        except ops.LostLease:
            return
        except GitHubError as exc:
            code, delay = exc.code, exc.retry_after
        except Exception as exc:
            storage = isinstance(exc, SQLAlchemyError) or ticket.kind != "ingest"
            code, delay = ("STORAGE_UNAVAILABLE" if storage else "INTERNAL_ERROR"), None
        try:
            await self.call(ops.fail, ticket, code, self.retries, delay)
        except ops.LostLease:
            pass
        except Exception:
            log.warning("Could not record job failure. Recovery will use lease expiration.")
