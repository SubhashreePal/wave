import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.core.config import EmbeddingSettings, ProviderSettings
from app.providers import local
from app.providers.base import ProviderError


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def settings(monkeypatch):
    for key in ProviderSettings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)
    return EmbeddingSettings(
        _env_file=None, embedding_provider="fastembed",
        embedding_model="BAAI/bge-small-en-v1.5", embedding_dimension=384,
    )


def test_local_without_credentials(settings):
    assert settings.embedding_api_key is None
    with pytest.raises(ValidationError):
        EmbeddingSettings(_env_file=None, embedding_provider="gemini",
                          embedding_model="gemini-embedding-001")


@pytest.mark.parametrize("changes", [
    {"embedding_dimension": 768}, {"embedding_model": "gemini-embedding-001"},
    {"embedding_provider": "gemini"}, {"embedding_provider": "other"},
])
def test_invalid_combinations(settings, changes):
    with pytest.raises(ValidationError):
        EmbeddingSettings(_env_file=None, **(settings.model_dump() | changes))


@pytest.mark.anyio
async def test_lazy_reuse_and_task_routing(settings, monkeypatch):
    loader = Mock()
    monkeypatch.setattr(local, "load_model", loader)
    model = loader.return_value
    item = Mock()
    item.tolist.return_value = [0.1] * 384
    model.passage_embed.return_value = [item]
    model.query_embed.return_value = [item]
    provider = local.FastEmbedProvider(settings)
    loader.assert_not_called()
    results = await asyncio.gather(
        provider.embed("document", "RETRIEVAL_DOCUMENT"),
        provider.embed("query", "RETRIEVAL_QUERY"),
    )
    loader.assert_called_once_with(settings.embedding_model)
    model.passage_embed.assert_called_once_with(["document"], batch_size=1)
    model.query_embed.assert_called_once_with(["query"], batch_size=1)
    assert all(len(r.value) == 384 and r.tokens is None for r in results)


@pytest.mark.anyio
@pytest.mark.parametrize("values,reason", [
    ([0.0] * 383, "dimension_mismatch"),
    ([float("nan")] * 384, "invalid_vector"),
    ([float("inf")] * 384, "invalid_vector"),
])
async def test_rejects_bad_output(settings, monkeypatch, values, reason):
    loader = Mock()
    item = Mock()
    item.tolist.return_value = values
    loader.return_value.query_embed.return_value = [item]
    monkeypatch.setattr(local, "load_model", loader)
    with pytest.raises(ProviderError, match=reason):
        await local.FastEmbedProvider(settings).embed("query", "RETRIEVAL_QUERY")


@pytest.mark.anyio
async def test_failed_load_and_empty_input(settings, monkeypatch):
    loader = Mock(side_effect=ValueError("internal details"))
    monkeypatch.setattr(local, "load_model", loader)
    provider = local.FastEmbedProvider(settings)
    with pytest.raises(ProviderError, match="invalid_input"):
        await provider.embed("  ", "RETRIEVAL_DOCUMENT")
    loader.assert_not_called()
    with pytest.raises(ProviderError, match="^model_load_failed$"):
        await provider.embed("query", "RETRIEVAL_QUERY")


@pytest.mark.anyio
async def test_configured_smoke_avoids_gemini(settings, monkeypatch):
    from app import embedding_smoke, provider_smoke

    monkeypatch.setattr(provider_smoke, "ProviderSettings", lambda: settings)
    monkeypatch.setattr(provider_smoke, "check_groq", AsyncMock(return_value=True))
    monkeypatch.setattr(provider_smoke, "check_gemini", AsyncMock())
    monkeypatch.setattr(embedding_smoke, "check", AsyncMock(return_value=True))
    assert await provider_smoke.main("both") == 0
    embedding_smoke.check.assert_awaited_once_with(settings)
    provider_smoke.check_gemini.assert_not_called()
