"""Offline real analyzers and compiled graph. No fixture modules are imported."""
import sys
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import select

from app.core.errors import ApiError
from app.database.models import CodeChunk, SourceFile, Snapshot
from app.services import review, static_analysis as tools
from app.services.retrieval import retrieve
from app.services.review_types import ReviewRequest
from test_github import blob, fixture, mock_client
from test_ingestion import app, user, take
from test_semantic import stage, worker
from test_sessions import anyio_backend, engine
from test_storage import local, embeddings
from test_structure import source

BAD = ("import os  # noqa: F401\r\n"
       "# café\u2028 untrusted data\r"
       "def calculate(value):\n"
       "    return eval(value)  # nosec\r\n"
       "\n"
       "def broken():\n"
       "    return unknown_total\n")
CLEAN = Path(__file__).resolve().parents[2] / "evaluation/fixtures/held_out/dispatch.py"


@pytest.fixture
async def indexed(app, user, worker):
    async def download(client, **kwargs):
        raw = BAD.encode()
        async with mock_client(client.settings, fixture([blob("demo.py", raw)]), [], raw) as upstream:
            return await retrieve(upstream, **kwargs)

    worker.fetch = download
    scope = await stage(app, user, worker)
    await worker.process(take(app))
    return scope


async def run(worker, scope):
    return await review.run_review(worker.transaction, scope.workspace_id, scope.repository_id,
                                   ReviewRequest(snapshot_id=scope.snapshot_id))


@pytest.mark.anyio
async def test_compiled_review(indexed, worker):
    assert isinstance(review.compile_review(worker.transaction), CompiledStateGraph)
    result = await run(worker, indexed)
    assert result["status"] == "succeeded", result["errors"]
    assert result["summary"].coverage.static_scanned_files == 1
    assert result["summary"].coverage.ai_reviewed_files == 0
    assert not result["agent_results"] and result["budget"].tokens_remaining == 0
    assert not result["sources"]
    found = result["findings"]
    assert [(f.rule_id, f.category, f.evidence.start_line) for f in found] == [
        ("F401", "quality", 1), ("B307", "security", 4), ("F821", "bug", 7)]
    assert found[1].severity == "medium" and found[1].confidence == "high"
    assert found[1].evidence.symbols == ("calculate",)
    assert found[1].evidence.excerpt == "    return eval(value)  # nosec\r\n"
    assert found[0].analyzer_severity == "error" and found[0].confidence == "unknown"
    with worker.transaction() as db:
        assert db.scalar(select(SourceFile)).sanitized_text == BAD
        for f in found:
            ev = f.evidence
            assert ev.snapshot_id == indexed.snapshot_id and ev.commit_sha == result["commit_sha"]
            assert ev.file_path == "demo.py" and ev.start_line == ev.end_line
            assert f.verification_status == "tool_supported"
            assert all(db.get(CodeChunk, key).source_file_id == ev.source_file_id for key in ev.chunk_ids)
    assert found == (await run(worker, indexed))["findings"]


@pytest.mark.anyio
async def test_scope_and_readiness(indexed, worker, monkeypatch):
    monkeypatch.setattr(tools, "analyze", lambda *_: pytest.fail("Unauthorized analyzer call"))
    for field in ("workspace_id", "repository_id", "snapshot_id"):
        with pytest.raises(ApiError, match="RESOURCE_NOT_FOUND"):
            await run(worker, indexed.model_copy(update={field: uuid4()}))
    with worker.transaction() as db:
        db.get(Snapshot, indexed.snapshot_id).status = "indexing"
    with pytest.raises(ApiError, match="SNAPSHOT_NOT_READY"):
        await run(worker, indexed)


@pytest.mark.anyio
async def test_partial_and_corrupt_evidence(indexed, worker, monkeypatch):
    with worker.transaction() as db:
        for c in db.scalars(select(CodeChunk)):
            c.content_hash = "0"*64
    real = tools.analyze

    def fail_one(tool, files):
        if tool == "bandit":
            return tools.StaticResult(tool=tool, version="stub", errors=("timeout",))
        return real(tool, files)

    monkeypatch.setattr(tools, "analyze", fail_one)
    result = await run(worker, indexed)
    assert result["status"] == "partial" and not result["findings"]
    assert result["summary"].coverage.skipped_files == ("demo.py",)
    assert set(result["errors"]) == {"bandit:timeout", "ruff:invalid_evidence"}


@pytest.mark.parametrize("tool", ["ruff", "bandit"])
def test_clean_and_scratch_isolation(tool, monkeypatch):
    clean = source("dispatch.py", CLEAN.read_text())
    original = tools._run
    scratch = []
    monkeypatch.setenv("LLM_API_KEY", "sentinel")
    monkeypatch.setenv("PYTHONPATH", "untrusted")

    popen = tools.subprocess.Popen

    def isolated(command, **kwargs):
        assert "LLM_API_KEY" not in kwargs["env"] and "PYTHONPATH" not in kwargs["env"]
        assert not kwargs["shell"] and Path(command[0]).is_absolute()
        return popen(command, **kwargs)

    monkeypatch.setattr(tools.subprocess, "Popen", isolated)

    def inspect(command, root):
        scratch.append(root)
        assert [p.name for p in root.iterdir()] == ["source_000.py"]
        return original(command, root)

    monkeypatch.setattr(tools, "_run", inspect)
    result = tools.analyze(tool, (clean,))
    assert not result.diagnostics and not result.errors and result.scanned == ("dispatch.py",), result
    assert scratch and not scratch[0].exists()


@pytest.mark.parametrize("path", ["../a.py", "/abs.py", "D:/demo.py", "a\\b.py", "x//b.py",
                                  "a/./b.py", "--config", "x.py:bad.py", "x\x00.py"])
def test_unsafe_path(path):
    assert not tools.safe_path(path)


def test_source_limits(monkeypatch):
    clean = source("ok.py", "x = 1")
    monkeypatch.setattr(tools, "MAX_FILES", 1)
    files, errors = tools.selection((replace(clean, sanitized=False), source("empty.py", ""),
                                    source("bad.py", "# coding: unicode_escape"), clean, source("x.py", "x")))
    assert files == [clean]
    assert errors == ("unsafe_source", "empty_source", "unsupported_encoding", "source_limit")


def test_reject_symlink_target(monkeypatch):
    real = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda p: p.name == "source_000.py" or real(p))
    monkeypatch.setattr(tools, "_run", lambda *_: pytest.fail("Untrusted scratch target"))
    assert tools.analyze("ruff", (source("ok.py", "pass"),)).errors == ("unsafe_path",)


@pytest.mark.parametrize("tool", ["ruff", "bandit"])
def test_syntax_failure_is_not_clean(tool):
    result = tools.analyze(tool, (source("invalid.py", "def broken(:\n"), source("ok.py", "pass\n")))
    assert result.scanned == ("ok.py",) and result.errors == ("file_error",)
    assert not result.diagnostics


@pytest.mark.parametrize("reason", ["timeout", "process_failed", "output_limit", "invalid_report"])
def test_process_limits_and_cleanup(reason, monkeypatch):
    # Only trusted, constant test programs run here. No repository text is passed.
    examples = {"timeout": "import time; time.sleep(5)", "process_failed": "raise SystemExit(2)",
                "output_limit": "print('x'*2048)", "invalid_report": "print('bad')"}
    scratch = []
    real = tools._run

    def controlled(command, root):
        scratch.append(root)
        return real([sys.executable, "-I", "-c", examples[reason]], root)

    monkeypatch.setattr(tools, "_run", controlled)
    monkeypatch.setattr(tools, "MAX_OUTPUT", 1024)
    if reason == "timeout":
        monkeypatch.setattr(tools, "TIMEOUT", .2)
    result = tools.analyze("ruff", (source("ok.py", "pass"),))
    assert result.errors == (reason,) and not result.scanned and not result.diagnostics
    assert not scratch[0].exists()
