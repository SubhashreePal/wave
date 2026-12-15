"""Offline GitHub contract tests. No repository requests leave MockTransport."""
import hashlib
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.config import GitHubSettings
from app.services.github import GitHubClient, GitHubError, normalize_url
from app.services.retrieval import retrieve
from app.services.source_policy import Entry, exclusion, screen

ROOT = "https://github.com/Test-Org/Sample.git/"
BASE = "/repos/test-org/sample"
COMMIT, TREE = "a" * 40, "b" * 40
TEXT = b"def f():\r\n    return 1\r\n"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def settings(monkeypatch):
    for key in GitHubSettings.model_fields:
        monkeypatch.delenv(key.upper(), raising=False)
    return GitHubSettings(_env_file=None)


def blob(path, raw=TEXT, mode="100644"):
    sha = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
    return dict(type="blob", mode=mode, path=path, sha=sha, size=len(raw))


def fixture(entries=None):
    return {
        "": dict(name="Sample", owner={"login": "Test-Org"}, private=False, visibility="public",
                 description="Test project", default_branch="main", language="Python", size=42),
        "/branches/main": {"name": "main", "commit": {"sha": COMMIT, "commit": {"tree": {"sha": TREE}}}},
        "/languages": {"Python": 45},
        f"/git/trees/{TREE}": {"truncated": False, "sha": TREE, "tree": entries or [blob("main.py")]},
    }


def mock_client(settings, data, calls, body=TEXT):
    def handler(request):
        assert request.method == "GET" and request.url.host == "api.github.com"
        assert request.url.path.startswith(BASE)
        suffix = request.url.path[len(BASE):]
        calls.append(suffix)
        if suffix.startswith("/git/blobs/"):
            assert request.headers["accept"] == "application/vnd.github.raw+json"
            return httpx.Response(200, content=body)
        if suffix.startswith("/git/trees/"):
            assert request.url.params["recursive"] == "1"
        return httpx.Response(200, json=data[suffix])
    return GitHubClient(ROOT, settings, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("suffix", ["", "/", ".git", ".git/"])
def test_normalize(suffix):
    assert normalize_url("https://GitHub.com/Test-Org/Sample_1.2"+suffix) == ("test-org", "sample_1.2")


@pytest.mark.parametrize("url", [
    "http://github.com/a/b", "https://gitlab.com/a/b", "https://github.com.evil.test/a/b",
    "https://user:pass@github.com/a/b", "https://github.com@localhost/a/b",
    "https://github.com:443/a/b", "https://github.com/a/b?x=1", "https://github.com/a/b#readme",
    "https://github.com/a/../", "https://github.com/a/%2fetc", "https://github.com/a/b/tree/main",
    "https://github.com/a/b\n", "https://github.com/a/b\\c", "https://github.com/a/.git",
    "file:///tmp/repo", "git@github.com:a/b.git", "https://127.0.0.1/a/b",
])
def test_untrusted_url(url):
    with pytest.raises(GitHubError, match="INVALID_GITHUB_URL"):
        normalize_url(url)


@pytest.mark.anyio
async def test_pinned_and_coverage(settings):
    entries = [blob("main.py"), blob(".env"), blob("link.py", mode="120000"),
               dict(path="module", type="commit", mode="160000", sha=COMMIT), blob("weights.pkl")]
    calls = []
    async with mock_client(settings, fixture(entries), calls) as client:
        result = await retrieve(client)
    assert calls == ["", "/branches/main", "/languages", f"/git/trees/{TREE}", "/git/blobs/"+entries[0]["sha"]]
    assert result.metadata.owner == "Test-Org" and result.metadata.commit_sha == COMMIT
    assert result.metadata.language_bytes == {"Python": 45} and result.metadata.size_kib == 42
    assert result.coverage.included == 1 and result.coverage.excluded == 4
    assert result.coverage.exclusion_reasons == dict(symlink=1, submodule=1, sensitive_path=1, unsupported_type=1)
    assert result.files[0].content.encode() == TEXT and result.files[0].line_count == 2
    assert result.files[0].content_hash == hashlib.sha256(TEXT).hexdigest()
    assert not result.files[0].modified and result.files[0].sanitized
    assert client.usage.requests == 5 and client.usage.source_bytes == len(TEXT)


@pytest.mark.anyio
async def test_private(settings):
    data, calls = fixture(), []
    data[""]["private"] = True
    async with mock_client(settings, data, calls) as client:
        with pytest.raises(GitHubError, match="INACCESSIBLE"):
            await retrieve(client)
    assert calls == [""]


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["truncated", "count", "total", "traversal", "wrong_tree", "missing_size", "budget"])
async def test_reject_before_blobs(settings, case):
    data, calls = fixture([blob("a.py"), blob("b.py")]), []
    tree = data[f"/git/trees/{TREE}"]
    if case == "truncated":
        tree["truncated"] = True
    if case == "count":
        settings.max_eligible_files = 1
    if case == "total":
        settings.max_source_bytes = len(TEXT)
    if case == "budget":
        settings.github_max_requests = 5
    if case == "traversal":
        tree["tree"][0]["path"] = "../a.py"
    if case == "wrong_tree":
        tree["sha"] = COMMIT
    if case == "missing_size":
        del tree["tree"][0]["size"]
    async with mock_client(settings, data, calls) as client:
        with pytest.raises(GitHubError):
            await retrieve(client)
    assert not any("/git/blobs/" in c for c in calls)


@pytest.mark.parametrize("path", ["tests/test_math.py", "README.md", "requirements.txt", "pyproject.toml",
                                  "docs/architecture.rst", "src/main.py"])
def test_allowed(path, settings):
    assert exclusion(Entry(**blob(path)), settings) is None


@pytest.mark.parametrize("path", [".env.local", "credentials.py", "private_key.pem", "venv/src.py",
                                  "node_modules/doc.md", "build/example.py", "app_pb2.py", "large.csv", "weights.onnx"])
def test_excluded(path, settings):
    assert exclusion(Entry(**blob(path)), settings)


def test_limits_and_toggles(settings):
    settings.max_file_bytes = 2
    assert exclusion(Entry(**blob("a.py")), settings) == "file_too_large"
    settings.github_include_docs = settings.github_include_manifests = False
    for path in ("README.md", "requirements.txt"):
        assert exclusion(Entry(**blob(path, b"x")), settings) == "unsupported_type"


@pytest.mark.parametrize("raw,reason", [(b"bad\x00data", "binary"), (b"\xff", "invalid_encoding"),
    (b"password = 'synthetic'", "suspected_secret"), (b"-----BEGIN RSA PRIVATE KEY-----", "suspected_secret"),
    (b"# auto-generated", "generated"), (b"version https://git-lfs.github.com/spec/v1", "lfs_pointer")])
def test_screen(raw, reason):
    assert screen(Entry(**blob("a.py", raw)), raw) == reason


def test_bom_and_lines():
    raw = b"\xef\xbb\xbf# first\r\n\r\n# third"
    source = screen(Entry(**blob("a.py", raw)), raw)
    assert source.modified and source.line_count == 3 and source.content == "# first\r\n\r\n# third"


@pytest.mark.anyio
async def test_secret_never_returned(settings):
    raw = b"print(1)\nAPI_KEY='synthetic-value'\nprint(2)"
    async with mock_client(settings, fixture([blob("a.py", raw)]), [], raw) as client:
        result = await retrieve(client)
        assert not result.files and result.exclusions[0].reason == "suspected_secret"
        assert "synthetic-value" not in result.model_dump_json()


@pytest.mark.anyio
@pytest.mark.parametrize("body", [b"x", b"x" * len(TEXT), TEXT + b"extra"])
async def test_wrong_length_or_sha(settings, body):
    async with mock_client(settings, fixture(), [], body) as client:
        with pytest.raises(GitHubError, match="BLOB_INTEGRITY_FAILED|REPOSITORY_TOO_LARGE"):
            await retrieve(client)


@pytest.mark.anyio
@pytest.mark.parametrize("status,headers,code", [
    (302, {"Location": "https://untrusted.example"}, "REDIRECT_REJECTED"),
    (401, {}, "GITHUB_PERMISSION_DENIED"), (403, {}, "GITHUB_PERMISSION_DENIED"),
    (404, {}, "REPOSITORY_INACCESSIBLE"), (429, {"Retry-After": "20"}, "RATE_LIMITED"),
    (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "4000000000"}, "RATE_LIMITED"),
    (503, {"Retry-After": "2"}, "PROVIDER_UNAVAILABLE"),
])
async def test_failure_no_retry(settings, status, headers, code):
    def handler(request):
        assert request.url.host == "api.github.com" and "authorization" not in request.headers
        return httpx.Response(status, headers=headers, text="upstream-private")

    async with GitHubClient(ROOT, settings, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GitHubError, match=code) as caught:
            await retrieve(client)
        assert client.usage.requests == 1 and "upstream-private" not in str(caught.value)
        if "Retry-After" in headers:
            assert caught.value.retry_after == int(headers["Retry-After"])


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["timeout", "temporary"])
async def test_bounded_retries(settings, monkeypatch, case):
    monkeypatch.setattr("asyncio.sleep", AsyncMock())

    def handler(request):
        if case == "timeout":
            raise httpx.ReadTimeout("private")
        return httpx.Response(502)
    async with GitHubClient(ROOT, settings, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GitHubError, match="GITHUB_TIMEOUT" if case == "timeout" else "PROVIDER_UNAVAILABLE"):
            await retrieve(client)
        assert client.usage.requests == 3


@pytest.mark.anyio
async def test_optional_auth_and_remaining(settings):
    from pydantic import SecretStr

    settings.github_token = SecretStr("synthetic-only")
    assert "synthetic-only" not in repr(settings)

    def handler(request):
        assert request.headers["authorization"] == "Bearer synthetic-only"
        return httpx.Response(200, json=fixture()[""], headers={"X-RateLimit-Remaining": "0"})
    async with GitHubClient(ROOT, settings, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GitHubError, match="RATE_LIMITED"):
            await retrieve(client)
        assert client.usage.requests == 1


@pytest.mark.anyio
async def test_stream_limit_without_length_header(settings):
    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield TEXT
            yield b"excess"
            raise AssertionError("must stop reading oversized response")

    def handler(request):
        return httpx.Response(200, stream=Body())
    async with GitHubClient(ROOT, settings, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GitHubError, match="REPOSITORY_TOO_LARGE"):
            await client.blob(blob("a.py")["sha"], len(TEXT))


@pytest.mark.anyio
async def test_retries_account_for_partial_bytes(settings, monkeypatch):
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    settings.max_source_bytes = len(TEXT)

    class Interrupted(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield TEXT[:4]
            raise httpx.ReadTimeout("interrupted")

    async with GitHubClient(ROOT, settings, transport=httpx.MockTransport(
            lambda request: httpx.Response(200, stream=Interrupted()))) as client:
        with pytest.raises(GitHubError, match="REPOSITORY_TOO_LARGE"):
            await client.blob(blob("a.py")["sha"], len(TEXT))
        assert client.usage.source_bytes == 4 and client.usage.requests == 1


@pytest.mark.anyio
async def test_optional_metadata_and_individual_size_filter(settings):
    settings.max_file_bytes = len(TEXT)
    data = fixture([blob("test.py"), blob("oversize.py", TEXT * 2)])
    data[""]["description"] = "token=synthetic-only"
    data["/languages"] = {}
    async with mock_client(settings, data, []) as client:
        result = await retrieve(client)
        assert result.metadata.language_bytes is None and result.metadata.description is None
        assert "language_distribution_unavailable" in result.warnings
        assert result.coverage.exclusion_reasons == {"file_too_large": 1}
        assert client.usage.source_bytes == len(TEXT)


@pytest.mark.anyio
async def test_malformed_response(settings):
    async with GitHubClient(ROOT, settings, transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=b"{broken"))) as client:
        with pytest.raises(GitHubError, match="UPSTREAM_INVALID_RESPONSE"):
            await retrieve(client)


@pytest.mark.anyio
async def test_retry_recovers(settings, monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    responses = iter([httpx.Response(503), httpx.Response(200, json={"ok": True})])
    async with GitHubClient(ROOT, settings, transport=httpx.MockTransport(
            lambda request: next(responses))) as client:
        assert await client.metadata() == {"ok": True}
        assert client.usage.requests == 2
        sleep.assert_awaited_once()


@pytest.mark.anyio
async def test_symlink_parent_rejected(settings):
    entries = [blob("linked", mode="120000"), blob("linked/test.py")]
    async with mock_client(settings, fixture(entries), []) as client:
        with pytest.raises(GitHubError, match="UNSAFE_TREE_PATH"):
            await retrieve(client)
        assert client.usage.source_bytes == 0
