import asyncio
import math
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol

import groq
import httpx
from pydantic import BaseModel

from ..core.config import ProviderSettings


@dataclass(frozen=True)
class Result[T]:
    value: T
    tokens: int | None
    attempts: int


class LanguageModel(Protocol):
    async def text(self, prompt: str) -> Result[str]: ...
    async def structured[T: BaseModel](self, prompt: str, schema: type[T]) -> Result[T]: ...


Task = Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"]


class Embeddings(Protocol):
    async def embed(self, text: str, task: Task) -> Result[list[float]]: ...


class ProviderError(Exception):
    """Only fixed, safe categories may cross the SDK boundary."""


def validate_vector(values: object, dimension: int) -> list[float]:
    if not isinstance(values, list) or len(values) != dimension:
        raise ProviderError("dimension_mismatch")
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
        raise ProviderError("invalid_vector")
    return values


def classify(exc: Exception) -> str:
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if getattr(exc, "code", None) in ("model_not_found", "model_decommissioned"):
        return "model_unavailable"
    if status == 403 and "free tier" in str(exc).lower() and "billing" in str(exc).lower():
        return "free_tier_access_denied"
    if status in (401, 403) or "API_KEY_INVALID" in str(exc):
        return "authentication_or_permission"
    if status == 404:
        return "model_unavailable"
    if status == 429:
        return "rate_limited"
    if status in (408, 504) or isinstance(exc, (TimeoutError, httpx.TimeoutException, groq.APITimeoutError)):
        return "timeout"
    if status in (500, 502, 503) or isinstance(exc, (httpx.TransportError, groq.APIConnectionError)):
        return "upstream_unavailable"
    if status == 400:
        return "request_rejected"
    return "invalid_response" if isinstance(exc, (ValueError, TypeError, AttributeError, IndexError)) else "sdk_failure"


@dataclass
class Budget:
    """Shared web and CLI budget. Reserve a whole request slot before each network attempt."""

    directory: Path
    provider: Literal["groq", "gemini"]
    requests: int
    tokens: int
    tokens_per_slot: int

    def remaining(self, day: str) -> int:
        slots = min(self.requests, self.tokens // self.tokens_per_slot)
        return sum(not (self.directory / f"{day}-{self.provider}-{slot}").exists() for slot in range(slots))

    def reserve(self) -> None:
        day = datetime.now(UTC).date()
        self.directory.mkdir(exist_ok=True)
        slots = min(self.requests, self.tokens // self.tokens_per_slot)
        for slot in range(slots):
            try:
                # Exclusive creation also fences concurrent runs in this checkout.
                (self.directory / f"{day}-{self.provider}-{slot}").touch(exist_ok=False)
                return
            except FileExistsError:
                continue
        raise ProviderError("daily_budget_exhausted")


@dataclass
class Policy:
    budget: Budget
    timeout: float
    retries: int

    @classmethod
    def configured(cls, settings: ProviderSettings, budget: Budget, *, smoke: bool = False):
        retries = 0 if smoke else settings.max_transient_retries
        return cls(budget, settings.provider_timeout_seconds, retries)

    def __post_init__(self):
        if not 0 <= self.retries <= 2 or not 0 < self.timeout <= 60:
            raise ProviderError("invalid_retry_policy")

    async def run[T](self, request: Callable[[], Awaitable[T]]) -> tuple[T, int]:
        for attempt in range(1, self.retries + 2):
            self.budget.reserve()
            try:
                async with asyncio.timeout(self.timeout):
                    return await request(), attempt
            except Exception as exc:  # noqa: BLE001 - normalize opaque SDK errors without exposing provider data
                category = classify(exc)
                headers = getattr(getattr(exc, "response", None), "headers", {}) or {}
                delayed = "retry-after" in headers or "Retry-After" in headers
            if delayed or category not in ("timeout", "upstream_unavailable") or attempt > self.retries:
                raise ProviderError(category)
            await asyncio.sleep(0.25 * 2 ** (attempt - 1) + random.uniform(0, 0.1))
        raise ProviderError("invalid_retry_policy")


def usage(value: object) -> int | None:
    if value is None:
        return None
    if type(value) not in (int, float) or not float(value).is_integer() or value < 0:
        raise ProviderError("invalid_response")
    return int(value)
