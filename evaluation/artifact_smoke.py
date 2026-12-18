"""Opt-in Neon test. Synthetic source, mocked review agents and optional bounded Groq calls."""
import argparse
import asyncio
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace
from time import perf_counter

from backend.app.chat_smoke import controlled_provider
from backend.app.main import storage
from backend.app.providers.adapters import GroqProvider
from backend.app.providers.base import Result
from backend.app.services import learning, pytest_generation
from .evaluate_retrieval import BASE, check, isolated
from .persistent_review import verify


class MockCases:
    model = "openai/gpt-oss-120b"
    client = SimpleNamespace(max_retries=0)
    policy = SimpleNamespace(retries=0, budget=SimpleNamespace(tokens_per_slot=1536))
    context, output = 1536, 384
    format_for = staticmethod(GroqProvider.format_for)
    prompt_bytes = GroqProvider.prompt_bytes

    async def structured(self, prompt, schema, *, system):
        check(schema is pytest_generation.WireCases, "Test-only mock")
        plan = schema(abstain=False, assumptions="Inputs are decimal strings.", cases=[
            {"kind": "normal", "args_json": '["42"]', "result_json": "42", "raises": ""},
            {"kind": "boundary", "args_json": '["0"]', "result_json": "0", "raises": ""},
            {"kind": "exception", "args_json": '["bad"]', "result_json": "", "raises": "ValueError"}])
        return Result(plan, None, 1)


@asynccontextmanager
async def mock_cases():
    print("Mocked test cases only")
    yield MockCases(), lambda: 0


async def exercise(app, worker, step, scope, owner, foreign, finding, *, live, tests_only):
    app.state.artifact_scope = worker.artifact_scope = scope
    requests = [
        ("tests", "/tests", "test_id", {"snapshot_id": str(scope.snapshot_id),
                                       "file_path": "expressions.py", "symbol_name": "parse_integer"}),
        ("roadmap", "/learning/roadmaps", "roadmap_id", {"review_id": finding["review_id"]}),
    ]
    completed = []
    if not live or tests_only:
        requests = requests[:1]
    async with (controlled_provider(len(requests)) if live else mock_cases()) as (provider, count):
        worker.artifact_provider = provider
        generate = provider.structured
        seen = set()

        async def measured(prompt, schema, *, system):
            check(schema in (pytest_generation.WireCases, learning.Lessons) and schema not in seen, "Duplicate role")
            seen.add(schema)
            started = perf_counter()
            response = await generate(prompt, schema, system=system)
            print(schema.__name__, "ms", round((perf_counter()-started)*1000), "tokens", response.tokens, flush=True)
            return response

        provider.structured = measured
        try:
            for kind, route, key, body in requests:
                path = BASE+route
                receipt = await owner.post(path, json=body)
                check(receipt.status_code == 202, "Submission")
                url = path+"/"+receipt.json()[key]
                await step(kind)
                check((await foreign.get(url)).status_code == 404, "Foreign read")
                result = await owner.get(url)
                check(result.status_code == 200, "Read")
                item = result.json()
                print(kind, item["status"], item["warnings"], flush=True)
                if item["status"] != "generated":
                    continue
                if kind == "tests":
                    file = await owner.get(url+"/download")
                    check(file.status_code == 200 and file.text == item["code"] and item["syntax_status"] == "valid"
                          and item["execution_status"] == "not_run", "Download")
                    check((await foreign.get(url+"/download")).status_code == 404, "Foreign download")
                    print("Synthetic test", ascii(item["code"]), "assumptions", ascii(item["assumptions"]), flush=True)
                else:
                    topic, = item["topics"]
                    check(item["partial_review"] and topic["supporting_finding_ids"] == [finding["id"]]
                          and topic["count"] == 1 and topic["priority"] == 2, "Traceability")
                    print("Synthetic lesson", ascii(topic), flush=True)
                completed.append(kind)
        finally:
            print("Groq HTTP attempts", count(), flush=True)
    check(len(completed) == len(requests), "Incomplete generation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    from functools import partial
    parser.add_argument("--neon", required=True, action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live-tests", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--mock-tests", action="store_true")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        with isolated() as (_, local):
            asyncio.run(verify(local, artifact_check=partial(exercise, live=args.live or args.live_tests, tests_only=args.live_tests)))
    except Exception as exc:
        raise SystemExit(f"Artifact check stopped ({type(exc).__name__})") from None
    finally:
        storage.close()
