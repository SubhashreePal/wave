"""Persistent review API tests with SQLite, real static analysis and mock specialists."""
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.database.models import CodeChunk, Job, Review, ReviewFinding
from app.providers.base import ProviderError
from app.services import ingestion as ops, jobs, review_jobs
from app.services.consolidation import consolidate
from app.services.review_types import Finding
from app.services.specialists import Specialists
from test_ingestion import app, user, take, JOBS, REPOS
from test_review import indexed
from test_semantic import worker
from test_sessions import anyio_backend, engine, browser, ME, START
from test_specialists import MockModel, proposal
from test_storage import local, embeddings

pytestmark = pytest.mark.anyio
URL = "/api/v1/reviews"
KEY = {"Idempotency-Key": "report-1"}


async def submit(user, scope):
    response = await user.post(URL, json={"snapshot_id": str(scope.snapshot_id)}, headers=KEY)
    assert response.status_code == 202, response.text
    return response.json()


def mock_team(worker, scope):
    provider = MockModel()
    threat = proposal("E1", "eval(value)") | {"title": "Unsafe eval", "severity": "high"}
    provider.responses = {"security": [threat]}
    worker.review_team = Specialists(scope, worker.storage, provider)
    return provider


async def test_static_only_and_isolation(app, worker, indexed, user):
    body = {"snapshot_id": str(indexed.snapshot_id)}
    assert (await user.post(URL, json=body | {"live": True})).status_code == 422
    assert (await user.post(URL, json=body, headers={"Origin": "https://evil.invalid"})).status_code == 403
    receipt = await submit(user, indexed)
    assert await submit(user, indexed) == receipt
    assert (await user.post(URL, json=body)).json() == receipt
    assert (await user.post(URL, json=body, headers={"Idempotency-Key": "other"})).status_code == 409
    path = URL + "/" + receipt["review_id"]
    async with browser(app) as other:
        assert (await other.post(URL, json=body)).status_code == 401
        await other.post(START)
        assert (await other.post(URL, json=body)).status_code == 404
        for link in (path, path+"/findings", URL+"?snapshot_id="+body["snapshot_id"], JOBS+receipt["job_id"]):
            assert (await other.get(link)).status_code == 404
        assert (await other.get(URL)).json()["items"] == []
    await worker.process(take(app))
    job = (await user.get(JOBS+receipt["job_id"])).json()
    assert job["status"] == "partial" and job["result"]["id"] == receipt["review_id"], job
    assert job["progress"]["completed"] == 3
    report = (await user.get(path)).json()
    assert report["coverage"]["static_scanned_files"] == 1 and report["coverage"]["ai_reviewed_files"] == 0
    assert report["execution"]["requests"] == 0 and "live_ai_disabled" in report["warnings"]
    assert report["findings_count"] == 3
    assert (await user.get(URL)).json()["items"] == [report]
    assert await submit(user, indexed) == receipt
    assert (await user.post(URL, json=body)).status_code == 429
    assert (await user.delete(ME)).status_code == 202
    await worker.process(take(app))
    with worker.transaction() as db:
        assert not db.scalar(select(Review)) and not db.scalar(select(ReviewFinding))
    assert worker.storage.vectors.count_chunks(indexed) == 0


async def test_consolidation_and_pagination(app, worker, indexed, user):
    provider = mock_team(worker, indexed)
    provider.responses["security"].append(proposal("E1", "eval(value)") | {"title": "Separate concern"})
    row = await submit(user, indexed)
    await worker.process(take(app))
    path = URL + "/" + row["review_id"]
    report = (await user.get(path)).json()
    assert report["status"] == "succeeded", report
    assert report["summary"]["observations"] == 5 and report["findings_count"] == 4
    assert report["execution"]["requests"] == 3 and report["execution"]["reported_tokens"] == 270
    first = (await user.get(path+"/findings?limit=1")).json()
    item, = first["items"]
    assert item["severity"] == "high" and item["confidence"] == "low"
    assert item["static_rule_ids"] == ["B307"] and item["agent"] == "security"
    assert item["start_line"] == 4 and item["commit_sha"] == report["commit_sha"]
    assert {p["confidence"] for p in item["provenance"]} == {"high", "low"}
    rest = (await user.get(path+"/findings?cursor="+first["next_cursor"])).json()["items"]
    assert [r["priority"] for r in rest] == [2, 3, 4]
    assert (await user.get(path+"/findings?category=security&severity=high")).json()["items"] == [item]
    assert (await user.get(path+"/findings?cursor="+str(uuid4()))).status_code == 404
    original = [item, *rest]
    observations = [Finding.model_validate(p) for r in original for p in r["provenance"]]
    rebuilt = consolidate(UUID(row["review_id"]), list(reversed(observations)))
    assert [str(f.id) for f in rebuilt] == [r["id"] for r in original]
    assert (await user.delete(f"{REPOS}/{indexed.repository_id}")).status_code == 202
    assert (await user.get(path)).status_code == 404
    await worker.process(take(app))
    with worker.transaction() as db:
        assert not db.scalar(select(Review)) and not db.scalar(select(ReviewFinding))


async def test_tool_support_does_not_verify_agent_claims(app, worker, indexed, user):
    provider = mock_team(worker, indexed)
    provider.responses["security"][0]["impact"] = "Unverified server compromise"
    receipt = await submit(user, indexed)
    await worker.process(take(app))
    path = URL + "/" + receipt["review_id"] + "/findings?category=security"
    item, = (await user.get(path)).json()["items"]
    observations = {p["origin"]: p for p in item["provenance"]}
    assert item["verification_status"] == "tool_supported"
    for field in ("title", "explanation", "impact", "recommendation"):
        assert item[field] == observations["static"][field]
    assert observations["agent"]["verification_status"] == "unverified"
    assert observations["agent"]["impact"] == "Unverified server compromise"


async def test_partial_specialists(app, worker, indexed, user):
    provider = mock_team(worker, indexed)
    provider.responses["quality"] = ProviderError("private-detail")
    row = await submit(user, indexed)
    await worker.process(take(app))
    report = (await user.get(URL+"/"+row["review_id"])).json()
    assert report["status"] == "partial" and report["coverage"]["failed_agents"] == ["quality"]
    assert "private-detail" not in str(report)
    assert report["summary"]["observations"] == 4 and report["execution"]["requests"] == 3


async def test_interrupted_and_stale(app, worker, indexed, user):
    provider = mock_team(worker, indexed)
    row = await submit(user, indexed)
    old = take(app)
    await worker.call(review_jobs.reserve, old, "bug")
    with worker.transaction() as db:
        db.get(Job, old.job).lease_until = jobs.utcnow() - timedelta(seconds=2)
    fresh = take(app)
    with pytest.raises(ops.LostLease):
        await worker.call(review_jobs.publish, old, indexed, {}, "specialists")
    await worker.process(fresh)
    assert not provider.calls
    report = (await user.get(URL+"/"+row["review_id"])).json()
    assert report["status"] == "partial" and "interrupted_specialists" in report["warnings"]
    assert report["execution"]["reserved_roles"] == ["bug"]
    assert report["execution"]["unknown_outcomes"] == ["bug"]


async def test_publish_retry_does_not_replay_specialists(app, worker, indexed, user, monkeypatch):
    provider = mock_team(worker, indexed)
    receipt = await submit(user, indexed)
    ticket = take(app)
    publish = review_jobs.publish

    def interrupted(db, *args):
        publish(db, *args)
        raise SQLAlchemyError("synthetic commit failure")

    with monkeypatch.context() as patch:
        patch.setattr(review_jobs, "publish", interrupted)
        await worker.process(ticket)
    with worker.transaction() as db:
        job = db.get(Job, ticket.job)
        assert job.status == "queued" and not db.scalar(select(ReviewFinding))
        job.next_attempt_at = None
    assert len(provider.calls) == 3
    provider.calls.clear()
    await worker.process(take(app))
    report = (await user.get(URL+"/"+receipt["review_id"])).json()
    assert report["status"] == "partial" and not provider.calls
    assert report["execution"]["unknown_outcomes"] == ["bug", "quality", "security"]
    assert report["findings_count"] == 3


async def test_revocation_during_review(app, worker, indexed, user):
    await submit(user, indexed)
    ticket = take(app)
    await user.delete(ME)
    with pytest.raises(ops.LostLease):
        await worker.call(review_jobs.reserve, ticket, "security")
    await worker.process(ticket)
    await worker.process(take(app))
    with worker.transaction() as db:
        assert not db.scalar(select(Review))


async def test_final_evidence_rollback(app, worker, indexed, user, monkeypatch):
    row = await submit(user, indexed)
    original = review_jobs.publish

    def changed(db, *args):
        for chunk in db.scalars(select(CodeChunk)):
            chunk.content_hash = "tampered"
        original(db, *args)

    monkeypatch.setattr(review_jobs, "publish", changed)
    await worker.process(take(app))
    report = (await user.get(URL+"/"+row["review_id"])).json()
    assert report["status"] == "failed" and report["findings_count"] == 0
    with worker.transaction() as db:
        assert not db.scalar(select(ReviewFinding)) and db.scalar(select(CodeChunk)).content_hash != "tampered"
