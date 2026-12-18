"""Two pinned synthetic cases. Only --live permits Groq. Never contact GitHub."""
import argparse
import asyncio
import json
import logging
from time import perf_counter
from types import SimpleNamespace
from uuid import uuid4

import httpx

from backend.app.chat_smoke import controlled_provider
from backend.app.core.config import GitHubSettings
from backend.app.database.models import Review
from backend.app.database.vectors import Scope
from backend.app.providers.adapters import GroqProvider
from backend.app.providers.base import ProviderError, Result
from backend.app.services import fixes, jobs, review
from backend.app.services.consolidation import verified_findings
from backend.app.services.review_types import Diagnostic, Finding, ReviewRequest
from backend.app.services.sources import read_sources
from backend.app.services.worker import Worker
from .evaluate_retrieval import BASE, check, fixture_fetch, isolated, step
from .fixture_git import pin
from .review_smoke import COMMIT


def seed(db, scope, security):
    # Independent annotation from specialist_expectations.md, never promote model output.
    sources = read_sources(db, scope.workspace_id, scope.repository_id, scope.snapshot_id)
    stats = next(src for src in sources if src.path == "stats.py")
    check(stats.content.startswith("def mean(values):\n    return sum(values) / len(values)\n"), "mean")
    location = Diagnostic(file_path=stats.path, start_line=2, end_line=2, column=5,
                          rule_id="fixture", analyzer_severity="medium", message="Zero divisor",
                          recommendation="Guard empty inputs", severity="medium", confidence="high")
    bug = Finding(id=uuid4(), category="bug", origin="agent", agent="bug",
                  title="Empty input", explanation="An empty list causes division by zero",
                  evidence=review._evidence(db, scope, stats, location),
                  supporting_quote="sum(values) / len(values)", column=5,
                  severity="medium", confidence="high", verification_status="evidence_supported",
                  recommendation="Guard empty inputs")
    job = jobs.create_job(db, scope.workspace_id, "review", scope.snapshot_id)
    job.status = "partial"
    db.flush()
    report = Review(snapshot_id=scope.snapshot_id, job_id=job.id, commit_sha=COMMIT, status="partial")
    db.add(report)
    db.flush()
    findings = verified_findings(db, scope, COMMIT, report.id, [bug, security])
    db.add_all(findings)
    return {f.category: f.id for f in findings}


class MockFix:
    model = "openai/gpt-oss-120b"
    client = SimpleNamespace(max_retries=0)
    policy = SimpleNamespace(retries=0, budget=SimpleNamespace(tokens_per_slot=1536))
    context, output = 1536, 384
    format_for = staticmethod(GroqProvider.format_for)
    prompt_bytes = GroqProvider.prompt_bytes

    async def structured(self, prompt, schema, *, system):
        data = json.loads(prompt)
        if data["issue"] == "Empty input":
            replacement = '    if not values:\n        raise ValueError("empty input")\n' + data["E1"]
            change, risk = "Reject empty lists", "Exception type changes"
        else:
            replacement = '    import ast\n    return ast.literal_eval(text)'
            change, risk = "Only parse literals", "Large inputs can exhaust resources"
        return Result(schema(ref="E1", abstain=False, original=data["E1"], replacement=replacement,
                             fix=change, why=data["why"], change=change, risk=risk,
                             assumptions="Small inputs only"), None, 1)


async def exercise(worker, scope, targets, provider):
    for role in ("bug", "security"):
        started = perf_counter()
        try:
            result = await fixes.propose(worker.transaction, scope.workspace_id, targets[role], provider)
        except ProviderError as exc:
            if isinstance(provider, MockFix):
                raise
            print(role, str(exc))
            if str(exc) in {"daily_budget_exhausted", "rate_limited", "authentication_or_permission"}:
                raise
            continue
        print(role, result.status, result.validation, "tokens", result.tokens,
              "end-to-end seconds", round(perf_counter()-started, 3))
        if isinstance(provider, MockFix):
            check(result.status == "proposed", "Mock validation failed")


async def run(live):
    commit, tree, files = pin("specialists")
    check(commit == COMMIT, "Unexpected revision")
    with isolated() as (app, storage):
        worker = Worker(app.state.transaction, storage, app.state.settings, fetch=fixture_fetch(commit, tree, files),
                        github=GitHubSettings(_env_file=None, github_token=None))
        origin = "http://127.0.0.1:8000"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=origin,
                                     headers={"Origin": origin}) as client:
            wid = (await client.post(BASE+"/sessions")).json()["workspace_id"]
            data = (await client.post(BASE+"/repositories", json={
                "url": "https://github.com/wave-fixture/specialists"})).json()
            scope = Scope(workspace_id=wid, snapshot_id=data["snapshot_id"], repository_id=data["repository_id"])
            await step(worker)
            await step(worker)
            state = await review.run_review(worker.transaction, scope.workspace_id, scope.repository_id,
                                            ReviewRequest(snapshot_id=scope.snapshot_id))
            security, = (f for f in state["findings"] if f.rule_id == "B307")
            with worker.transaction() as db:
                targets = seed(db, scope, security)
            if live:
                async with controlled_provider(2) as (provider, count):
                    try:
                        await exercise(worker, scope, targets, provider)
                    finally:
                        print("Groq HTTP attempts", count())
            else:
                print("Mock generation")
                await exercise(worker, scope, targets, MockFix())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--mock", action="store_true")
    mode.add_argument("--live", action="store_true")
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(run(parser.parse_args().live))
    except Exception as exc:
        raise SystemExit(f"Fixture check stopped ({type(exc).__name__})") from None
