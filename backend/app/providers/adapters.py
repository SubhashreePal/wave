import json

from google.genai import types
from google.genai.client import AsyncClient
from groq import AsyncGroq
from pydantic import BaseModel, ValidationError

from ..core.config import ProviderSettings
from .base import Policy, ProviderError, Result, Task, usage, validate_vector


class GroqProvider:
    def __init__(self, client: AsyncGroq, settings: ProviderSettings, policy: Policy):
        self.client = client
        self.model = settings.llm_model
        self.policy = policy
        self.output = min(settings.llm_max_output_tokens or 512, 512)
        self.context = min(settings.llm_max_context_tokens or 1536, 1536)

    async def models(self) -> set[str]:
        response, _ = await self.policy.run(self.client.models.list)
        try:
            return {m.id for m in response.data if getattr(m, "active", True)}
        except (AttributeError, TypeError):
            raise ProviderError("invalid_response") from None

    async def text(self, prompt: str) -> Result[str]:
        return await self._generate(prompt, None)

    @staticmethod
    def format_for(schema):
        return {"type": "json_schema", "json_schema": {
            "name": schema.__name__, "strict": True, "schema": schema.model_json_schema(),
        }}

    def prompt_bytes(self, schema, system):
        return (min(self.context, self.policy.budget.tokens_per_slot) - self.output
                - len(json.dumps(self.format_for(schema)).encode()) - len(system.encode()) - 128)

    async def structured[T: BaseModel](self, prompt: str, schema: type[T], *, system="") -> Result[T]:
        result = await self._generate(prompt, self.format_for(schema), system)
        try:
            parsed = schema.model_validate_json(result.value, strict=True, extra="forbid")
        except ValidationError:
            raise ProviderError("invalid_structured_response") from None
        return Result(parsed, result.tokens, result.attempts)

    async def _generate(self, prompt: str, fmt: dict | None, system: str = "") -> Result[str]:
        # Conservative UTF-8 allowance for synthetic input, schema and chat framing.
        size = len(system.encode()) + len(prompt.encode()) + len(json.dumps(fmt).encode()) + 128
        if not prompt.strip() or size + self.output > min(self.context, self.policy.budget.tokens_per_slot):
            raise ProviderError("context_limit")
        options = {"response_format": fmt} if fmt else {}
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": prompt})
        data, attempts = await self.policy.run(lambda: self.client.chat.completions.create(
            model=self.model, messages=messages,
            max_completion_tokens=self.output, reasoning_effort="low", temperature=0,
            **options,
        ))
        try:
            choice = data.choices[0]
            content = choice.message.content
            if data.model != self.model or choice.finish_reason != "stop" or not isinstance(content, str) or not content.strip():
                raise ProviderError("invalid_response")
            tokens = usage(getattr(data.usage, "total_tokens", None))
            return Result(content.strip(), tokens, attempts)
        except (AttributeError, TypeError, IndexError):
            raise ProviderError("invalid_response") from None


class GeminiProvider:
    def __init__(self, client: AsyncClient, settings: ProviderSettings, policy: Policy):
        self.client = client
        if settings.embedding_provider != "gemini":
            raise ProviderError("wrong_provider")
        self.model = settings.embedding_model
        self.dimension = settings.embedding_dimension
        self.policy = policy

    async def embed(self, text: str, task: Task) -> Result[list[float]]:
        if task not in ("RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY") or not text.strip():
            raise ProviderError("invalid_input")
        if len(text.encode()) + 32 > self.policy.budget.tokens_per_slot:
            raise ProviderError("context_limit")
        config = types.EmbedContentConfig(task_type=task, output_dimensionality=self.dimension)
        data, attempts = await self.policy.run(lambda: self.client.models.embed_content(
            model=self.model, contents=text, config=config,
        ))
        try:
            if data.truncated or not data.embeddings or len(data.embeddings) != 1:
                raise ProviderError("invalid_response")
            item = data.embeddings[0]
            if getattr(item.statistics, "truncated", False):
                raise ProviderError("invalid_response")
            vector = validate_vector(item.values, self.dimension)
            tokens = getattr(data.usage_metadata, "total_token_count", None)
            if tokens is None:
                tokens = getattr(item.statistics, "token_count", None)
            return Result(vector, usage(tokens), attempts)
        except (AttributeError, TypeError):
            raise ProviderError("invalid_response") from None
