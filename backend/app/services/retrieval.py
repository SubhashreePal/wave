"""Retrieve an immutable public snapshot into memory. No persistence or indexing."""
import asyncio
from collections import Counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from ..core.config import GitHubSettings
from .github import SHA, GitHubClient, GitHubError
from .source_policy import SECRET, Entry, Source, check_path, exclusion, screen


class Metadata(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    owner: str
    name: str
    description: str | None = Field(repr=False)
    default_branch: str
    visibility: Literal["public"]
    size_kib: int = Field(ge=0)
    language: str | None
    language_bytes: dict[str, int] | None
    commit_sha: str = Field(pattern="^[0-9a-f]{40}$")
    tree_sha: str = Field(pattern="^[0-9a-f]{40}$")


class Excluded(BaseModel):
    path: str
    reason: str


class Coverage(BaseModel):
    tree_complete: bool
    total_files: int
    eligible: int
    included: int
    excluded: int
    included_bytes: int
    lines: int
    exclusion_reasons: dict[str, int]


class Retrieval(BaseModel):
    metadata: Metadata
    tree: list[Entry]
    files: list[Source]
    exclusions: list[Excluded]
    coverage: Coverage
    warnings: list[str]


async def noop(*args):
    pass


async def describe(client: GitHubClient, warnings: list[str], progress=noop, pinned=None) -> Metadata:
    data = await client.metadata()
    if data["private"] is not False or data["visibility"] != "public":
        raise GitHubError("REPOSITORY_INACCESSIBLE")
    owner, name = data["owner"]["login"], data["name"]
    if (owner.lower(), name.lower()) != (client.owner, client.name):
        raise GitHubError("UPSTREAM_INVALID_RESPONSE")
    description = data.get("description")
    if description and SECRET.search(description):
        description = None
        warnings.append("description_omitted")
    await progress("resolving_commit")
    if pinned:
        branch, sha, tree_sha = pinned
    else:
        branch = data["default_branch"]
        commit = (await client.branch(branch))["commit"]
        sha, tree_sha = commit["sha"], commit["commit"]["tree"]["sha"]
        if not all(isinstance(v, str) and v for v in (branch, sha, tree_sha)):
            raise GitHubError("UPSTREAM_INVALID_RESPONSE")
        if not SHA.fullmatch(sha) or not SHA.fullmatch(tree_sha):
            raise GitHubError("UPSTREAM_INVALID_RESPONSE")
    await progress("inspecting_tree", (branch, sha, tree_sha))
    try:
        languages = await client.languages()
    except GitHubError as exc:
        if exc.code != "REPOSITORY_INACCESSIBLE":
            raise
        languages = {}
    if any(type(count) is not int or count < 0 for count in languages.values()):
        raise GitHubError("UPSTREAM_INVALID_RESPONSE")
    if not languages:
        warnings.append("language_distribution_unavailable")
    return Metadata(owner=owner, name=name, description=description, default_branch=branch,
                    visibility=data["visibility"], size_kib=data["size"], language=data.get("language"),
                    language_bytes=languages or None, commit_sha=sha, tree_sha=tree_sha)


def plan(data: dict, tree_sha: str, settings: GitHubSettings):
    if data["truncated"] is True:
        raise GitHubError("REPOSITORY_TOO_LARGE")
    if data["truncated"] is not False or data["sha"] != tree_sha:
        raise GitHubError("UPSTREAM_INVALID_RESPONSE")
    entries = TypeAdapter(list[Entry]).validate_python(data["tree"])
    paths = {}
    candidates, excluded = [], []
    size = 0
    types = {"040000": "tree", "100644": "blob", "100755": "blob",
             "120000": "blob", "160000": "commit"}
    for entry in entries:
        check_path(entry.path)
        if (entry.path in paths or types.get(entry.mode) != entry.type
                or (entry.type == "blob" and entry.size is None)):
            raise GitHubError("UPSTREAM_INVALID_RESPONSE")
        paths[entry.path] = entry.type
        if entry.type == "tree":
            continue
        reason = exclusion(entry, settings)
        if reason:
            excluded.append(Excluded(path=entry.path, reason=reason))
        else:
            candidates.append(entry)
            size += entry.size
            if len(candidates) > settings.max_eligible_files or size > settings.max_source_bytes:
                raise GitHubError("REPOSITORY_TOO_LARGE")
    for path in paths:
        parent, _, _ = path.rpartition("/")
        if parent and paths.get(parent) != "tree":
            raise GitHubError("UNSAFE_TREE_PATH")
    if not any(entry.path.lower().endswith((".py", ".pyi")) for entry in candidates):
        raise GitHubError("UNSUPPORTED_LANGUAGE")
    return entries, candidates, excluded


async def _retrieve(client: GitHubClient, progress, pinned) -> Retrieval:
    warnings = []
    metadata = await describe(client, warnings, progress, pinned)
    tree = await client.tree(metadata.tree_sha)
    entries, candidates, excluded = plan(tree, metadata.tree_sha, client.settings)
    remaining = client.usage.remaining
    if remaining is not None and remaining < len(candidates):
        raise GitHubError("RATE_LIMITED", client.reset_delay())
    if len(candidates) + client.usage.requests > client.settings.github_max_requests:
        raise GitHubError("REQUEST_BUDGET_EXHAUSTED")
    files = []
    await progress("downloading_files", None, 0, len(candidates))
    for i, entry in enumerate(candidates, 1):
        source = screen(entry, await client.blob(entry.sha, entry.size))
        if isinstance(source, str):
            excluded.append(Excluded(path=entry.path, reason=source))
        else:
            files.append(source)
        if i % 10 == 0 or i == len(candidates):
            await progress("downloading_files", None, i, len(candidates))
    if not any(f.language == "Python" for f in files):
        warnings.append("no_usable_python_source")
    if excluded:
        warnings.append("files_excluded")
    coverage = Coverage(tree_complete=True, total_files=len(files) + len(excluded),
                        eligible=len(candidates), included=len(files), excluded=len(excluded),
                        included_bytes=sum(f.size_bytes for f in files), lines=sum(f.line_count for f in files),
                        exclusion_reasons=dict(Counter(item.reason for item in excluded)))
    return Retrieval(metadata=metadata, tree=entries, files=files, exclusions=excluded,
                     coverage=coverage, warnings=warnings)


async def retrieve(client: GitHubClient, *, progress=noop, pinned=None) -> Retrieval:
    try:
        async with asyncio.timeout(client.settings.github_deadline_seconds):
            return await _retrieve(client, progress, pinned)
    except TimeoutError:
        raise GitHubError("GITHUB_TIMEOUT") from None
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
        raise GitHubError("UPSTREAM_INVALID_RESPONSE") from None
