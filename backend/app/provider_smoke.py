"""Explicit, synthetic-only smoke check. Never imported by FastAPI."""
import argparse
import asyncio
import logging
from pathlib import Path
from time import perf_counter

import httpx
from google import genai
from google.genai import types
from groq import AsyncGroq
from pydantic import BaseModel, ConfigDict, ValidationError

from .core.config import ProviderSettings
from .providers.adapters import GeminiProvider, GroqProvider, validate_vector
from .providers.base import Budget, Policy, ProviderError, Result

CODE = "def average(values):\n    return sum(values) / len(values)"
USAGE = Path(__file__).resolve().parents[2] / ".provider-usage"


class Diagnosis(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    exception: str
    failing_input: list[int]


async def measure(label, call, check) -> bool:
    start = perf_counter()
    try:
        result = await call()
        elapsed = (perf_counter() - start) * 1000
        detail = ""
        if isinstance(result, Result):
            detail = f" tokens={result.tokens if result.tokens is not None else 'unknown'}"
            if isinstance(result.value, list):
                detail += f" dimensions={len(result.value)}"
            result = result.value
        passed = check(result)
        print(label, "PASS" if passed else "unexpected_answer", f"{elapsed:.1f}ms", detail)
        return passed
    except ProviderError as exc:
        print(label, str(exc), f"{(perf_counter() - start) * 1000:.1f}ms")
        return False


async def check_groq(s: ProviderSettings) -> bool:
    budget = Budget(USAGE, "groq", min(6, s.llm_daily_request_limit or 6),
                    min(9216, s.llm_daily_token_limit or 9216), 1536)
    async with AsyncGroq(
        api_key=s.llm_api_key.get_secret_value(), base_url="https://api.groq.com",
        timeout=s.provider_timeout_seconds, max_retries=0,
        http_client=httpx.AsyncClient(trust_env=False, follow_redirects=False),
    ) as client:
        llm = GroqProvider(client, s, Policy.configured(s, budget, smoke=True))

        def available(ids):
            for model in ("openai/gpt-oss-120b", "openai/gpt-oss-20b"):
                print(model, "listed" if model in ids else "unavailable")
            return s.llm_model in ids

        if not await measure("Groq catalog", llm.models, available):
            return False
        if not await measure(s.llm_model + " text", lambda: llm.text("Reply with exactly WAVE"),
                             lambda text: text == "WAVE"):
            return False
        prompt = "Identify the Python exception and a minimal list of integers triggering it.\n" + CODE
        return await measure("Groq structured code analysis", lambda: llm.structured(prompt, Diagnosis),
                             lambda d: d.exception == "ZeroDivisionError" and d.failing_input == [])


async def check_gemini(s: ProviderSettings) -> bool:
    if s.embedding_provider != "gemini" or not s.embedding_api_key:
        print("Gemini is not configured. No request sent.")
        return False
    budget = Budget(USAGE, "gemini", min(4, s.embedding_daily_request_limit or 4),
                    min(1024, s.embedding_daily_token_limit or 1024), 256)
    options = types.HttpOptions(
        base_url="https://generativelanguage.googleapis.com",
        timeout=int(s.provider_timeout_seconds * 1000),
        retry_options=types.HttpRetryOptions(attempts=1),
        async_client_args={"follow_redirects": False, "trust_env": False},
    )
    with genai.Client(api_key=s.embedding_api_key.get_secret_value(), vertexai=False,
                      http_options=options) as client:
        async with client.aio as aio:
            provider = GeminiProvider(aio, s, Policy.configured(s, budget, smoke=True))
            for task, text in (("RETRIEVAL_DOCUMENT", CODE),
                               ("RETRIEVAL_QUERY", "What happens for an empty list?")):
                if not await measure(s.embedding_model + " " + task,
                                     lambda: provider.embed(text, task), lambda vector: bool(vector)):
                    return False
    return True


async def main(provider: str) -> int:
    # Negative control is local. Never send a deliberately malformed API request.
    try:
        validate_vector([float("nan")], 1)
    except ProviderError:
        print("Local invalid-vector rejection PASS")
    else:
        return 1
    try:
        settings = ProviderSettings()
    except ValidationError:
        print("Invalid provider configuration. Check .env against .env.example.")
        return 1
    results = []
    checks = {"groq": check_groq, "gemini": check_gemini}
    if settings.embedding_provider == "fastembed":
        from .embedding_smoke import check as check_local

        checks["fastembed"] = check_local
    selected = ["groq", settings.embedding_provider] if provider == "both" else [provider]
    for name in selected:
        check = checks[name]
        try:
            results.append(await check(settings))
        except Exception:
            print(check.__name__, "local client or configuration failure")
            results.append(False)
    return int(not all(results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", required=True, action="store_true")
    parser.add_argument("--provider", choices=["both", "groq", "gemini"], default="both")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    raise SystemExit(asyncio.run(main(args.provider)))
