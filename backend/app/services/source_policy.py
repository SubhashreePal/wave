"""Text-only policy. Never import, evaluate or write repository content."""
import hashlib
import re
from pathlib import PurePosixPath

from pydantic import BaseModel, ConfigDict, Field

from ..core.config import GitHubSettings
from .github import GitHubError

IGNORED = frozenset({
    ".git", ".github", ".tox", ".nox", ".venv", "venv", "virtualenv", "env", "site-packages",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", "vendor",
    "third_party", "dist", "build", "generated", "_build", "datasets", "data", "artifacts",
    ".aws", ".ssh", ".gnupg", ".azure", ".kube", ".config", ".envs", "virtualenvs",
})
MANIFESTS = {"requirements.txt", "pyproject.toml", "setup.cfg", "pipfile", "poetry.lock", "uv.lock"}
SENSITIVE = re.compile(
    r"(^|[._-])(env|credentials?|secrets?|passwords?|tokens?|private[_-]?key|id_rsa|id_ed25519|"
    r"settings|config|local_settings|netrc|pypirc|npmrc|service[_-]?account)([._-]|$)"
    r"|\.(pem|key|pfx|p12|keystore|jks|crt|kdbx)$"
)
SECRET = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_)[a-z0-9_]{16,}"
    r"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[a-z0-9_-]{30,}|(?:sk-|gsk_|xox[baprs]-)[a-z0-9_-]{16,}"
    r"|://[^\s/:@]+:[^\s/@]+@|bearer\s+[a-z0-9._~-]{10,}"
    r"|(?:password|passwd|authorization|api[_-]?key|access[_-]?key|secret|token|private[_-]?key)"
    r"""["']?\s*[:=]\s*["']?[^\s"'#,;]+""", re.IGNORECASE,
)


class Entry(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    path: str = Field(min_length=1, max_length=4096)
    mode: str
    type: str
    sha: str = Field(pattern="^[0-9a-f]{40}$")
    size: int | None = Field(default=None, ge=0)


class Source(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    path: str
    blob_sha: str
    content: str = Field(repr=False)
    content_hash: str
    line_count: int
    size_bytes: int
    language: str | None
    sanitized: bool = True
    modified: bool


def check_path(path: str):
    if (any(part in ("", ".", "..") for part in path.split("/"))
            or any(ord(c) < 32 or c in "\\:\x7f" for c in path)):
        raise GitHubError("UNSAFE_TREE_PATH")


def exclusion(entry: Entry, settings: GitHubSettings) -> str | None:
    path = PurePosixPath(entry.path.lower())
    name = path.name
    if entry.mode == "120000":
        return "symlink"
    if entry.type == "commit":
        return "submodule"
    if any(SENSITIVE.search(part) or SECRET.search(part) for part in path.parts):
        return "sensitive_path"
    if IGNORED.intersection(path.parts[:-1]) or any(part.endswith(".egg-info") for part in path.parts):
        return "ignored_directory"
    if name.endswith(("_pb2.py", "_pb2_grpc.py", ".generated.py", ".min.py")):
        return "generated"
    if entry.size > settings.max_file_bytes:
        return "file_too_large"
    if path.suffix in (".py", ".pyi"):
        return None
    if settings.github_include_manifests and (
        name in MANIFESTS or (name.endswith(".txt") and
                              (name.startswith("requirements") or "requirements" in path.parts))
    ):
        return None
    if settings.github_include_docs and (name in ("readme", "readme.txt")
            or path.suffix in (".md", ".rst", ".mdx") or ("docs" in path.parts and path.suffix == ".txt")):
        return None
    return "unsupported_type"


def source_lines(text: str) -> int:
    # Python source uses CRLF, CR or LF. Form feeds and Unicode separators
    # inside comments and strings must not shift citation line numbers.
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.count("\n") + int(bool(normalized) and not normalized.endswith("\n"))


def screen(entry: Entry, raw: bytes) -> Source | str:
    # Git hashes the object header and original bytes. Verify before decoding.
    header = f"blob {len(raw)}\0".encode("ascii")
    if len(raw) != entry.size or hashlib.sha1(header + raw, usedforsecurity=False).hexdigest() != entry.sha:
        raise GitHubError("BLOB_INTEGRITY_FAILED")
    if any(byte < 32 and byte not in (9, 10, 12, 13) for byte in raw):
        return "binary"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "invalid_encoding"
    if SECRET.search(text):
        return "suspected_secret"
    if text.startswith("version https://git-lfs.github.com/spec/"):
        return "lfs_pointer"
    if re.search(r"(?i)auto[- ]?generated|generated (?:file|by).*do not edit", text[:512]):
        return "generated"
    content = text.encode("utf-8")
    return Source(path=entry.path, blob_sha=entry.sha, content=text,
                  content_hash=hashlib.sha256(content).hexdigest(),
                  line_count=source_lines(text), size_bytes=len(raw),
                  language="Python" if entry.path.lower().endswith((".py", ".pyi")) else None,
                  modified=raw != content)
