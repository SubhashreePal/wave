"""Bounded GET-only transport for public GitHub repositories."""
import asyncio
import json
import math
import random
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from ..core.config import GitHubSettings

ROOT = re.compile(
    r"https://github\.com/([a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?)/([a-z0-9._-]{1,104})/?",
    re.ASCII | re.IGNORECASE,
)
SHA = re.compile("[a-f0-9]{40}")


class GitHubError(Exception):
    """Only fixed codes and retry timing escape the upstream boundary."""
    def __init__(self, code: str, retry_after: int | None = None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def normalize_url(url: str) -> tuple[str, str]:
    match = ROOT.fullmatch(url)
    if not match:
        raise GitHubError("INVALID_GITHUB_URL")
    owner, name = (part.lower() for part in match.groups())
    name = name.removesuffix(".git")
    if ("--" in owner or not name.strip(".") or len(name) > 100 or name.endswith(".git")
            or name.endswith(".")):
        raise GitHubError("INVALID_GITHUB_URL")
    return owner, name


@dataclass
class Usage:
    requests: int = 0
    remaining: int | None = None
    reset_at: int | None = None
    source_bytes: int = 0


def number(value: str | None) -> int | None:
    return int(value) if value and re.fullmatch("[0-9]{1,12}", value) else None


class GitHubClient:
    def __init__(self, url: str, settings: GitHubSettings, *, transport=None):
        self.owner, self.name = normalize_url(url)
        self.settings = settings
        self.usage = Usage()
        headers = {"User-Agent": "WAVE-retrieval", "Accept-Encoding": "identity",
                   "X-GitHub-Api-Version": "2026-03-10"}
        if settings.github_token:
            headers["Authorization"] = "Bearer " + settings.github_token.get_secret_value()
        self._http = httpx.AsyncClient(headers=headers, trust_env=False, follow_redirects=False,
                                       timeout=settings.github_timeout_seconds, transport=transport)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        await self._http.aclose()

    def _reserve(self):
        if self.usage.requests >= self.settings.github_max_requests:
            raise GitHubError("REQUEST_BUDGET_EXHAUSTED")
        if self.usage.remaining == 0:
            raise GitHubError("RATE_LIMITED", self.reset_delay())
        self.usage.requests += 1

    def reset_delay(self) -> int:
        return max(1, math.ceil(self.usage.reset_at - time.time())) if self.usage.reset_at else 60

    def _status(self, response: httpx.Response):
        headers = response.headers
        remaining = number(headers.get("x-ratelimit-remaining"))
        if remaining is not None:
            self.usage.remaining = remaining
        self.usage.reset_at = number(headers.get("x-ratelimit-reset")) or self.usage.reset_at
        retry = number(headers.get("retry-after"))
        status = response.status_code
        if status == 200:
            return
        if status == 429 or (status == 403 and (remaining == 0 or "retry-after" in headers)):
            raise GitHubError("RATE_LIMITED", retry or self.reset_delay())
        if status in (401, 403):
            raise GitHubError("GITHUB_PERMISSION_DENIED")
        if status in (404, 409, 451):
            raise GitHubError("REPOSITORY_INACCESSIBLE")
        if 300 <= status < 400:
            raise GitHubError("REDIRECT_REJECTED")
        if status in (408, 500, 502, 503, 504):
            if "retry-after" in headers:
                raise GitHubError("PROVIDER_UNAVAILABLE", retry or 60)
            raise TemporaryFailure
        raise GitHubError("UPSTREAM_INVALID_RESPONSE")

    async def _get(self, suffix: str, limit: int, *, blob=False) -> bytes:
        url = f"https://api.github.com/repos/{self.owner}/{self.name}{suffix}"
        accept = "application/vnd.github.raw+json" if blob else "application/vnd.github+json"
        for attempt in range(self.settings.max_transient_retries + 1):
            # A partially received retry still consumes the source download budget.
            if blob and self.usage.source_bytes + limit > self.settings.max_source_bytes:
                raise GitHubError("REPOSITORY_TOO_LARGE")
            self._reserve()
            try:
                async with asyncio.timeout(self.settings.github_timeout_seconds):
                    async with self._http.stream("GET", url, headers={"Accept": accept}) as response:
                        self._status(response)
                        if response.headers.get("content-encoding", "identity") != "identity":
                            raise GitHubError("UPSTREAM_INVALID_RESPONSE")
                        if (number(response.headers.get("content-length")) or 0) > limit:
                            raise GitHubError("REPOSITORY_TOO_LARGE")
                        data = bytearray()
                        async for chunk in response.aiter_bytes():
                            if blob:
                                self.usage.source_bytes += len(chunk)
                            if len(data) + len(chunk) > limit or self.usage.source_bytes > self.settings.max_source_bytes:
                                raise GitHubError("REPOSITORY_TOO_LARGE")
                            data.extend(chunk)
                        return bytes(data)
            except (TimeoutError, httpx.TimeoutException):
                code = "GITHUB_TIMEOUT"
            except (httpx.DecodingError, httpx.InvalidURL):
                raise GitHubError("UPSTREAM_INVALID_RESPONSE") from None
            except (TemporaryFailure, httpx.TransportError):
                code = "PROVIDER_UNAVAILABLE"
            if attempt == self.settings.max_transient_retries:
                raise GitHubError(code)
            await asyncio.sleep(0.25 * 2**attempt + random.uniform(0, 0.1))
        raise GitHubError("PROVIDER_UNAVAILABLE")

    async def _json(self, suffix: str, limit=256 * 1024):
        raw = await self._get(suffix, limit)
        try:
            value = json.loads(raw)
        except (ValueError, RecursionError):
            raise GitHubError("UPSTREAM_INVALID_RESPONSE") from None
        if not isinstance(value, dict):
            raise GitHubError("UPSTREAM_INVALID_RESPONSE")
        return value

    async def metadata(self):
        return await self._json("")

    async def languages(self):
        return await self._json("/languages")

    async def branch(self, name: str):
        if (not name or len(name) > 255 or any(p in ("", ".", "..") for p in name.split("/"))
                or any(ord(c) < 33 or c in "\\?#%" for c in name)):
            raise GitHubError("UPSTREAM_INVALID_RESPONSE")
        branch = await self._json("/branches/" + quote(name, safe=""))
        if branch.get("name") != name:
            raise GitHubError("UPSTREAM_INVALID_RESPONSE")
        return branch

    async def tree(self, sha: str):
        if not SHA.fullmatch(sha):
            raise GitHubError("UPSTREAM_INVALID_RESPONSE")
        return await self._json(f"/git/trees/{sha}?recursive=1", 4 * 1024 * 1024)

    async def blob(self, sha: str, size: int):
        if not SHA.fullmatch(sha) or not 0 <= size <= self.settings.max_file_bytes:
            raise GitHubError("UPSTREAM_INVALID_RESPONSE")
        return await self._get(f"/git/blobs/{sha}", size, blob=True)


class TemporaryFailure(Exception):
    """Retry only transient responses without server-specified backoff."""
