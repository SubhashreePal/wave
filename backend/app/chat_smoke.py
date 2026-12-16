"""Opt-in verification on one temporary public sampleproject snapshot. No listening server."""
import argparse
import asyncio
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
from groq import AsyncGroq

from .core.config import ProviderSettings
from .ingestion_smoke import BASE, check, poll, run, storage
from .provider_smoke import USAGE
from .providers.adapters import GroqProvider
from .providers.base import Budget, Policy

QUESTIONS = (
    "What does add_one return?",
    "How does test_add_one check add_one?",
    "What does the lint session in noxfile.py run?",
    "Which database stores customer invoices in this project?",
)


@asynccontextmanager
async def controlled_provider(cap):
    settings = ProviderSettings()
    if settings.llm_model != "openai/gpt-oss-120b":
        raise RuntimeError("Unexpected model")
    budget = Budget(USAGE, "groq", min(6, settings.llm_daily_request_limit or 6),
                    min(9216, settings.llm_daily_token_limit or 9216), 1536)
    requests = 0

    async def count(request):
        nonlocal requests
        requests += 1
        if requests > cap:
            raise RuntimeError("Request cap")

    async with AsyncGroq(api_key=settings.llm_api_key.get_secret_value(), base_url="https://api.groq.com",
                         timeout=settings.provider_timeout_seconds, max_retries=0,
                         http_client=httpx.AsyncClient(trust_env=False, follow_redirects=False,
                                                       event_hooks={"request": [count]})) as client:
        provider = GroqProvider(client, settings, Policy.configured(settings, budget, smoke=True))
        provider.output = min(384, provider.output)

        yield provider, lambda: requests


async def smoke():
    async with controlled_provider(len(QUESTIONS)) as (provider, requests):
        async def verify(app, worker, scope, owner, foreign):
            app.state.chat_scope = worker.chat_scope = scope
            worker.chat_provider = provider
            outcomes = []
            try:
                for question in QUESTIONS:
                    result = await owner.post(BASE+"/chat", json={"question": question, "snapshot_id": str(scope.snapshot_id)},
                                              headers={"Idempotency-Key": str(uuid4())})
                    check(result.status_code == 202, "chat admission")
                    row = result.json()
                    job = await poll(owner, row["job_id"])
                    path = BASE+"/conversations/"+row["conversation_id"]+"/messages"
                    check((await foreign.get(path)).status_code == 404, "private conversation")
                    msg = (await owner.get(path)).json()["items"][-1]
                    check(msg["id"] == job["result"]["id"] and msg["snapshot_id"] == str(scope.snapshot_id),
                          "snapshot-pinned result")
                    print(question, msg["grounding_status"], msg["answer"], flush=True)
                    outcomes.append((msg["grounding_status"], bool(msg["citations"])))
                    for ref in msg["citations"]:
                        print(ref["file_path"], ref["symbol"], ref["start_line"], ref["end_line"],
                              ref["start_offset"], ref["end_offset"], flush=True)
                check(outcomes == [("cited", True)] * 3 + [("insufficient_evidence", False)],
                      "three cited replies and one abstention")
            finally:
                app.state.chat_scope = worker.chat_scope = worker.chat_provider = None

        try:
            await run(verify)
        finally:
            print("Groq HTTP attempts", requests(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(smoke())
    except Exception as exc:
        raise SystemExit(f"Chat smoke failed ({type(exc).__name__})") from None
    finally:
        storage.close()
