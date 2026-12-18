"""ASGI, synthetic screened snapshots and real interrupts. No remote requests."""
import hashlib
from datetime import timedelta
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select

from app.database.models import Job, Patch, SourceFile
from app.providers.base import ProviderError
from app.services import approval, ingestion, jobs
from test_fixes import Fake, PATCH, TEXT, injected, target
from test_github import COMMIT
from test_ingestion import app, user, take, REPOS
from test_review import indexed
from test_semantic import worker
from test_sessions import anyio_backend, engine, browser, START, ME
from test_storage import local, embeddings

pytestmark = pytest.mark.anyio
URL = "/api/v1/fixes"
EXPECTED = PATCH.replace("@@ -1,2 +1,2 @@", "@@ -1,5 +1,5 @@") + " \n \n def count(items):\n"
BODY = {"patch_digest": hashlib.sha256(EXPECTED.encode()).hexdigest()}


def upstream(sha=COMMIT):
    def handler(request):
        assert request.method == "GET"
        if not sha:
            return httpx.Response(404)
        if "/branches/" in request.url.path:
            return httpx.Response(200, json={"name": "main", "commit": {"sha": sha}})
        return httpx.Response(200, json={"name": "sample", "owner": {"login": "test-org"}, "private": False,
                                        "visibility": "public", "default_branch": "main"})
    return httpx.MockTransport(handler)


@pytest.fixture
async def queued(target, app, worker, indexed, user):
    data = {"finding_id": str(target[2])}
    assert (await user.post(URL, json=data)).status_code == 403
    app.state.fix_scope = worker.fix_scope = indexed
    app.state.freshness_transport = upstream()
    worker.fix_provider = Fake()
    headers = {"Idempotency-Key": "first"}
    receipt = await user.post(URL, json=data, headers=headers)
    assert receipt.status_code == 202, receipt.text
    assert (await user.post(URL, json=data, headers=headers)).json() == receipt.json()
    path = URL + "/" + receipt.json()["patch_id"]
    assert (await user.get(path)).json()["applicability_status"] == "generating"
    return path


@pytest.fixture
async def pending(queued, worker, app, user):
    await worker.process(take(app))
    response = await user.get(queued)
    assert response.status_code == 200, response.text
    row = response.json()
    assert row["approval_status"] == "pending" and row["patch_digest"] == BODY["patch_digest"], row
    assert row["diff"] == EXPECTED and row["validation"]["removed"] == ["B307"]
    assert worker.fix_provider.calls == 1
    return queued


async def test_approval_export_cleanup(pending, user, worker, app, indexed, monkeypatch):
    # PostgreSQL's clock SELECT can flush pending ORM changes before commit.
    def database_clock(db):
        db.flush()
        return jobs.utcnow()

    monkeypatch.setattr(ingestion, "now", database_clock)
    link = pending + "/download"
    approve = pending + "/approve"
    assert (await user.get(link)).status_code == 409
    assert (await user.post(approve, json=BODY, headers={"Origin": "https://evil.invalid"})).status_code == 403
    assert (await user.post(approve, json={"patch_digest": "0"*64})).status_code == 409
    async with browser(app) as other:
        assert (await other.get(pending)).status_code == 401
        await other.post(START)
        assert (await other.get(pending)).status_code == 404
        assert (await other.get(link)).status_code == 404
        assert (await other.post(approve, json=BODY)).status_code == 404
    for _ in range(2):
        assert (await user.post(approve, json=BODY)).json()["status"] == "approved"
    assert (await user.post(pending+"/reject", json=BODY)).status_code == 409
    file = await user.get(link)
    assert file.content == EXPECTED.encode() and ".patch" in file.headers["Content-Disposition"]
    app.state.freshness_transport = upstream("f"*40)
    assert (await user.get(link)).status_code == 409
    app.state.freshness_transport = upstream(None)
    assert (await user.get(link)).status_code == 502
    with worker.transaction() as db:
        assert db.scalar(select(SourceFile)).sanitized_text == TEXT
        thread = db.scalar(select(Patch.graph_thread_id))
    assert (await user.delete(f"{REPOS}/{indexed.repository_id}")).status_code == 202
    await worker.process(take(app))
    with worker.transaction() as db:
        assert not db.scalar(select(Patch))
        assert not approval.saver(db).get({"configurable": {"thread_id": thread}})


async def test_reject(pending, user, app, worker):
    for _ in range(2):
        assert (await user.post(pending+"/reject", json=BODY)).json()["status"] == "rejected"
    assert (await user.post(pending+"/approve", json=BODY)).status_code == 409
    assert (await user.get(pending+"/download")).status_code == 409
    await user.delete(ME)
    await worker.process(take(app))
    with worker.transaction() as db:
        assert not db.scalar(select(Patch))


async def test_changed_pending(pending, user, worker):
    with worker.transaction() as db:
        row = db.get(Patch, UUID(pending.split("/")[-1]))
        row.diff = EXPECTED.replace("int(value)", "str(value)")
        row.digest = forged = hashlib.sha256(row.diff.encode()).hexdigest()
    assert (await user.post(pending+"/approve", json={"patch_digest": forged})).status_code == 409


async def test_changed_after_approval(pending, user, worker):
    assert (await user.post(pending+"/approve", json=BODY)).status_code == 200
    with worker.transaction() as db:
        db.scalar(select(SourceFile)).sanitized_text += "# changed"
    assert (await user.get(pending+"/download")).status_code == 409


@pytest.mark.parametrize("failure", [True, False])
async def test_failed_or_invalid(queued, user, app, worker, failure):
    worker.fix_provider.draft = ProviderError("timeout") if failure else Fake.draft.model_copy(
        update={"original": "def count(items):"})
    await worker.process(take(app))
    info = (await user.get(queued)).json()
    assert info["applicability_status"] == "invalid" and info["diff"] is None
    assert (await user.post(queued+"/approve", json=BODY)).status_code == 409
    assert worker.fix_provider.calls == 1


async def test_interrupted_generation(queued, user, app, worker):
    ticket = take(app)
    with worker.transaction() as db:
        db.get(Job, ticket.job).lease_until = jobs.utcnow() - timedelta(seconds=5)
    assert take(app) is None
    await worker.process(ticket)
    assert worker.fix_provider.calls == 0
    assert (await user.get(queued)).json()["applicability_status"] == "invalid"
