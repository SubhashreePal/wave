from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from google.genai import types
from pydantic import ValidationError

from app.core.config import ProviderSettings
from app.provider_smoke import Diagnosis
from app.providers.adapters import GeminiProvider, GroqProvider, validate_vector
from app.providers.base import Budget, Policy, ProviderError


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def settings(monkeypatch):
    for key in ProviderSettings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)
    return ProviderSettings(
        _env_file=None, llm_provider="groq", llm_model="openai/gpt-oss-120b",
        embedding_provider="gemini", embedding_model="gemini-embedding-001",
        llm_api_key="synthetic-only", embedding_api_key="synthetic-only",
    )


@pytest.fixture
def policy(tmp_path):
    return Policy(Budget(tmp_path, "groq", 3, 4608, 1536), 1, 2)


def test_config(settings):
    assert "synthetic-only" not in repr(settings)
    with pytest.raises(ValidationError):
        ProviderSettings(_env_file=None)
    with pytest.raises(ValidationError):
        ProviderSettings(_env_file=None, **(settings.model_dump() | {"llm_model": "other"}))


def completion(content):
    choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")
    return SimpleNamespace(model="openai/gpt-oss-120b", choices=[choice],
                           usage=SimpleNamespace(total_tokens=42))


@pytest.mark.anyio
async def test_generation(settings, policy):
    client = Mock()
    create = client.chat.completions.create = AsyncMock(side_effect=[
        completion("WAVE"), completion('{"exception":"ZeroDivisionError","failing_input":[]}'),
    ])
    provider = GroqProvider(client, settings, policy)
    assert (await provider.text("test")).value == "WAVE"
    result = await provider.structured("analyze", Diagnosis)
    assert result.value.exception == "ZeroDivisionError"
    assert result.tokens == 42
    assert create.call_args.kwargs["response_format"]["json_schema"]["strict"]
    assert create.call_args.kwargs["model"] == settings.llm_model


@pytest.mark.anyio
@pytest.mark.parametrize("content", [None, " ", "bad json", '{}',
    '{"exception":"x","failing_input":["1"]}', '{"exception":"x","failing_input":[],"extra":1}'])
async def test_invalid_result(settings, policy, content):
    client = Mock()
    client.chat.completions.create = AsyncMock(return_value=completion(content))
    with pytest.raises(ProviderError, match="invalid"):
        await GroqProvider(client, settings, policy).structured("test", Diagnosis)


@pytest.mark.anyio
@pytest.mark.parametrize("task", ["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"])
async def test_embedding(settings, policy, task):
    client = Mock()
    response = types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=[0.5] * 768)])
    client.models.embed_content = AsyncMock(return_value=response)
    result = await GeminiProvider(client, settings, policy).embed("example", task)
    assert len(result.value) == 768 and result.tokens is None
    kwargs = client.models.embed_content.call_args.kwargs
    assert kwargs["config"].task_type == task
    assert kwargs["config"].output_dimensionality == 768
    assert kwargs["model"] == settings.embedding_model


@pytest.mark.parametrize("values", [None, [], [1, 2], [True], ["0"], [float("nan")], [float("inf")]])
def test_invalid_vectors(values):
    with pytest.raises(ProviderError):
        validate_vector(values, 1)


@pytest.mark.anyio
@pytest.mark.parametrize("status,category", [
    (401, "authentication"), (403, "permission"), (404, "model_unavailable"), (429, "rate_limited"),
])
async def test_no_retry_or_leak(policy, status, category):
    error = Exception("synthetic-only")
    error.status_code = status
    request = AsyncMock(side_effect=error)
    with pytest.raises(ProviderError, match=category) as caught:
        await policy.run(request)
    assert "synthetic-only" not in str(caught.value)
    assert request.await_count == 1


@pytest.mark.anyio
async def test_transient_retry_and_daily_limit(policy, monkeypatch):
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    request = AsyncMock(side_effect=[TimeoutError(), TimeoutError(), "ok"])
    assert await policy.run(request) == ("ok", 3)
    with pytest.raises(ProviderError, match="budget"):
        await policy.run(request)
    assert request.await_count == 3


@pytest.mark.anyio
async def test_limits_before_call(settings, policy):
    client = Mock()
    client.chat.completions.create = AsyncMock()
    with pytest.raises(ProviderError, match="context_limit"):
        await GroqProvider(client, settings, policy).text("x" * 2000)
    client.chat.completions.create.assert_not_called()
    policy.budget.tokens = 1
    with pytest.raises(ProviderError, match="budget"):
        await policy.run(AsyncMock())


@pytest.mark.anyio
async def test_free_tier_denial(policy):
    from google.genai.errors import APIError

    exc = APIError(403, {"error": {"message": "Free tier denied. Billing synthetic-only"}})
    request = AsyncMock(side_effect=exc)
    with pytest.raises(ProviderError, match="^free_tier_access_denied$"):
        await policy.run(request)
    request.assert_awaited_once()


@pytest.mark.anyio
async def test_timeout_is_bounded(policy):
    import asyncio

    policy.timeout = 0.01
    policy.retries = 0
    with pytest.raises(ProviderError, match="timeout"):
        await policy.run(lambda: asyncio.sleep(1))


@pytest.mark.anyio
async def test_wrong_dimension_from_sdk(settings, policy):
    client = Mock()
    response = types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=[0.5])])
    client.models.embed_content = AsyncMock(return_value=response)
    with pytest.raises(ProviderError, match="dimension_mismatch"):
        await GeminiProvider(client, settings, policy).embed("example", "RETRIEVAL_QUERY")


def test_retry_configuration(settings, policy):
    assert Policy.configured(settings, policy.budget).retries == 2
    assert Policy.configured(settings, policy.budget, smoke=True).retries == 0


@pytest.mark.anyio
async def test_gemini_only_smoke(settings, monkeypatch):
    from app import provider_smoke

    monkeypatch.setattr(provider_smoke, "ProviderSettings", lambda: settings)
    groq_check = AsyncMock()
    gemini_check = AsyncMock(return_value=False)
    monkeypatch.setattr(provider_smoke, "check_groq", groq_check)
    monkeypatch.setattr(provider_smoke, "check_gemini", gemini_check)
    assert await provider_smoke.main("gemini") == 1
    groq_check.assert_not_called()
    gemini_check.assert_awaited_once_with(settings)
