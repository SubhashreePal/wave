"""Day 2 regression checks. No external HTTP or persistent stores."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.database.models import Job, Repository, Snapshot, Workspace
from app.services import ingestion as ops, jobs
from app.services.source_policy import Entry, screen
from test_github import blob
from test_ingestion import BODY, REPOS, app, submit, take, user, worker
from test_sessions import ME, START, anyio_backend, browser, engine


@pytest.mark.parametrize(("raw", "count"), [
    (b"", 0), (b"# first\r# second\r\n# third\n", 3),
    (b"\x0c# section\npass\n", 2), ("# a\u2028b\u0085c\npass".encode(), 2),
])
def test_physical_source_lines(raw, count):
    file = screen(Entry(**blob("file.py", raw)), raw)
    assert file.line_count == count and file.content.encode() == raw


@pytest.mark.anyio
async def test_contract(user):
    schema = (await user.get("/openapi.json")).json()
    routes = schema["paths"]
    scheme = schema["components"]["securitySchemes"]["WorkspaceSession"]
    assert scheme["in"] == "cookie" and scheme["name"] == "wave_session"
    assert not routes[START]["post"].get("security")
    for path, methods in routes.items():
        for method in methods.values():
            if path.startswith("/api/v1/") and path != START:
                assert method["security"] == [{"WorkspaceSession": []}]
    assert "503" in routes["/ready"]["get"]["responses"]
    assert "200" not in routes[START + "/unlock"]["post"]["responses"]
    post = routes[REPOS]["post"]
    assert post["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("/Submission")
    for code, name in [("202", "Accepted"), ("409", "ErrorResponse"), ("422", "ErrorResponse")]:
        assert post["responses"][code]["content"]["application/json"]["schema"]["$ref"].endswith("/" + name)
    assert "progress" in schema["components"]["schemas"]["JobInfo"]["properties"]


@pytest.mark.anyio
async def test_ambiguous_keys(user):
    response = await user.post(REPOS, json=BODY, headers=[("Idempotency-Key", "x"), ("Idempotency-Key", "y")])
    assert response.status_code == 422 and not (await user.get(REPOS)).json()["items"]


@pytest.mark.anyio
async def test_invalid_target_does_not_starve_queue(app, user):
    with app.state.transaction() as db:
        broken = Job(workspace_id=db.scalar(select(Workspace.id)), type="ingest", status="queued",
                     created_at=jobs.utcnow() - timedelta(days=1))
        db.add(broken)
        db.flush()
        jid = broken.id
    async with browser(app) as other:
        await other.post(START)
        row = await submit(other)
    assert take(app) is None
    assert str(take(app).job) == row["job_id"]
    with app.state.transaction() as db:
        assert db.get(Job, jid).status == "failed"


@pytest.mark.anyio
async def test_workspace_revoked_mid_job(app, user):
    await submit(user)
    first = take(app)
    assert (await user.delete(ME)).status_code == 202
    with app.state.transaction() as db, pytest.raises(ops.LostLease):
        ops.persist(db, first, None)
    await worker(app).process(take(app))
    with app.state.transaction() as db:
        assert not db.scalar(select(Workspace))


@pytest.mark.anyio
async def test_interrupted_large_cleanup(app, user):
    await submit(user)
    with app.state.transaction() as db:
        repo = db.scalar(select(Repository))
        db.add_all(Snapshot(workspace_id=repo.workspace_id, repository_id=repo.id,
                            embedding_version="source_only") for _ in range(6))
    await user.delete(ME)
    first = take(app)
    with app.state.transaction() as db:
        db.get(Job, first.job).lease_until = jobs.utcnow() - timedelta(seconds=1)
    replacement = take(app)
    assert first.token != replacement.token
    w = worker(app)
    await w.process(replacement)
    with app.state.transaction() as db:
        assert len(db.scalars(select(Snapshot)).all()) == 2
        assert db.get(Job, first.job).status == "queued"
        assert db.scalar(select(Workspace)).deleted_at
    await w.process(take(app))
    assert w.storage.vectors.purge_snapshot.call_count == 7
    with app.state.transaction() as db:
        assert not db.scalar(select(Workspace)) and not db.scalar(select(Snapshot))
