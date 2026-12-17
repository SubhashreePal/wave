"""One isolated, synthetic review. Only --live can send the three bounded prompts."""
import argparse
import asyncio
import logging
import json
from time import perf_counter

import httpx

from backend.app.chat_smoke import controlled_provider
from backend.app.core.config import GitHubSettings
from backend.app.database.vectors import Scope
from backend.app.services.review import run_review
from backend.app.services.review_types import ReviewRequest
from backend.app.services.specialists import ROLES, SCHEMA, Specialists
from backend.app.services.worker import Worker
from .evaluate_retrieval import BASE, check, fixture_fetch, isolated, step
from .fixture_git import pin

COMMIT = "5cc58689acbb2dff5fdd5ab4f5b479fb91ffaa5b"


async def run():
    commit, tree, files = pin("specialists")
    check(commit == COMMIT, "Unexpected fixture revision")
    with isolated() as (app, storage):
        worker = Worker(app.state.transaction, storage, app.state.settings, fetch=fixture_fetch(commit, tree, files),
                        github=GitHubSettings(_env_file=None, github_token=None))
        origin = "http://127.0.0.1:8000"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=origin,
                                     headers={"Origin": origin}) as client:
            wid = (await client.post(BASE+"/sessions")).json()["workspace_id"]
            try:
                data = (await client.post(BASE+"/repositories", json={
                    "url": "https://github.com/wave-fixture/specialists"})).json()
                scope = Scope(workspace_id=wid, snapshot_id=data["snapshot_id"], repository_id=data["repository_id"])
                await step(worker)
                await step(worker)
                async with controlled_provider(3) as (provider, count):
                    try:
                        provider.output = min(provider.output, 320)
                        generate = provider.structured
                        observed = {}
                        expected = {"bug": {"mean", "count"}, "security": {"parse_user_input", "parse_integer"},
                                    "quality": {"normalize_label", "label_length"}}

                        async def checked(prompt, schema, *, system):
                            role = next(r for r in ROLES if SCHEMA[r] is schema)
                            symbols = {item[3] for item in json.loads(prompt).values()}
                            check(role not in observed and expected[role] <= symbols, "Fixture coverage")
                            observed[role] = True
                            print(role, "target and clean control present")
                            return await generate(prompt, schema, system=system)

                        provider.structured = checked
                        team = Specialists(scope, storage, provider)
                        started = perf_counter()
                        state = await run_review(worker.transaction, scope.workspace_id, scope.repository_id,
                                                 ReviewRequest(snapshot_id=scope.snapshot_id), team=team)
                        print("Review seconds", round(perf_counter()-started, 3))
                    finally:
                        print("Groq HTTP attempts", count())
                print(state["summary"])
                print("Static rules", [(f.rule_id, f.evidence.file_path, f.evidence.start_line)
                                       for f in state["findings"] if f.origin == "static"])
                for role in ROLES:
                    print(role, state["runs"][role])
                    for f in state["agent_results"].get(role, ()):
                        e = f.evidence
                        check(e.commit_sha == COMMIT and e.snapshot_id == scope.snapshot_id, "Wrong source")
                        print(e.file_path, e.symbols, e.start_line, e.end_line, f.supporting_quote, f.assessment, f.severity, f.confidence,
                              f.title, f.explanation, f.impact, f.recommendation)
                check(not state["summary"].coverage.failed_agents, "Incomplete specialist verification")
            finally:
                check((await client.delete(BASE+"/sessions/me")).status_code == 202, "Cleanup")
                await step(worker)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(run())
    except Exception as exc:
        raise SystemExit(f"Review verification failed ({type(exc).__name__})") from None
