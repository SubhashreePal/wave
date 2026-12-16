"""Synthetic data only. Token checks use the pinned offline tokenizer."""
import hashlib
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session
from tokenizers import Tokenizer

from app.core.errors import ApiError
from app.database.models import Repository, Snapshot, SourceFile, Workspace
from app.providers.local import snapshot
from app.services import jobs
from app.services.chunking import analyze_snapshot
from app.services.source_policy import source_lines
from app.services.sources import StoredSource, read_sources
from app.services.structure import inspect_source
from test_sessions import engine

SCOPE = (UUID(int=1), UUID(int=2), UUID(int=3))
CODE = '''"""A module."""
import os as system
from .helpers import trace as log

@log
class Café(Base):
    """Example."""
    @staticmethod
    async def run(x: int = 1) -> int:
        """Return the result."""
        def nested():
            import math
            return x
        return nested()

    def normal(self):
        pass

async def task():
    pass
'''


def source(path, text, modified=False):
    data = text.encode()
    raw = (b"\xef\xbb\xbf" if modified else b"") + data
    blob = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
    return StoredSource(*SCOPE, uuid4(), "a"*40, path, "Python" if path.endswith(".py") else "Text",
                        blob, hashlib.sha256(data).hexdigest(), True, modified, source_lines(text), text)


@pytest.fixture
def stored(engine):
    with engine.connect() as conn:
        conn.connection.driver_connection.create_function("clock_timestamp", 0, lambda: jobs.utcnow().isoformat(" "))
        with Session(conn) as db, db.begin():
            wid, rid, sid = SCOPE
            f = source("app.py", CODE, True)
            db.add(Workspace(id=wid, session_hash="synthetic", expires_at=jobs.utcnow()+timedelta(hours=1)))
            db.flush()
            db.add(Repository(id=rid, workspace_id=wid, owner="demo", name="test"))
            db.flush()
            db.add(Snapshot(id=sid, repository_id=rid, workspace_id=wid, status="ingested",
                            branch="main", commit_sha=f.commit_sha, tree_sha="b"*40, embedding_version="source_only",
                            coverage_json=dict(tree_complete=True, failed=0, included=1, lines=f.line_count,
                                               included_bytes=len(CODE.encode())+3)))
            db.flush()
            db.add(SourceFile(id=f.source_file_id, snapshot_id=sid, path=f.path, language=f.language,
                              sanitized_text=f.content, content_hash=f.content_hash, line_count=f.line_count,
                              blob_sha=f.blob_sha, modified=True, sanitized=True, parse_status="unparsed"))
            db.flush()
            yield db, f


def test_read_and_inventory(stored):
    db, f = stored
    sources = read_sources(db, *SCOPE)
    assert sources == (f,)
    info = inspect_source(sources[0])
    assert info.status == "parsed" and info.docstring == "A module."
    cls, run, nested, method, task = info.symbols
    assert (cls.kind, cls.start_line, cls.end_line, cls.docstring) == ("class", 5, 17, "Example.")
    assert run.qualified_name == "Café.run" and run.kind == "async_method"
    assert run.decorators == ("staticmethod",) and (run.start_line, run.end_line) == (8, 14)
    assert run.signature == "async def run(x: int=1) -> int:" and run.docstring == "Return the result."
    assert nested.qualified_name == "Café.run.nested" and nested.kind == "function"
    assert method.kind == "method" and task.kind == "async_function"
    assert [(i.module, i.alias, i.scope) for i in info.imports] == [
        ("os", "system", ""), (".helpers", "log", ""), ("math", None, "Café.run.nested")]


@pytest.mark.parametrize("case", ["workspace", "repo", "snapshot", "expired", "revoked", "deleted",
                                  "queued", "missing", "unsafe", "corrupt"])
def test_read_denied(stored, case):
    db, f = stored
    ids = list(SCOPE)
    if case in ("workspace", "repo", "snapshot"):
        ids[("workspace", "repo", "snapshot").index(case)] = uuid4()
    elif case == "expired":
        db.get(Workspace, ids[0]).last_seen_at = jobs.utcnow() - timedelta(days=2)
    elif case == "revoked":
        db.get(Workspace, ids[0]).deleted_at = jobs.utcnow()
    elif case == "deleted":
        db.get(Repository, ids[1]).deleted_at = jobs.utcnow()
    elif case == "queued":
        db.get(Snapshot, ids[2]).status = "queued"
    elif case == "missing":
        db.delete(db.get(SourceFile, f.source_file_id))
    elif case == "unsafe":
        db.get(SourceFile, f.source_file_id).sanitized = False
    else:
        db.get(SourceFile, f.source_file_id).sanitized_text += "# changed"
    with pytest.raises(ApiError) as exc:
        read_sources(db, *ids)
    assert exc.value.code == ("SNAPSHOT_NOT_READY" if case in ("queued", "missing", "unsafe", "corrupt")
                              else "RESOURCE_NOT_FOUND")


def test_synthetic_snapshot(stored):
    db, f = stored
    sources = read_sources(db, *SCOPE) + (
        source("long.py", "class Long:\r\n    def work(self):\r" + "        x = x + 1\n"*360),
        source("mixed.py", "# a\u2028b\r\n\f@trace\rdef δοκιμή():\n    return '🌊'\r"),
        source("broken.py", "def missing(:\n    pass\n"),
        source("limit.py", "value = " + "1+"*600 + "2\n"),
        source("README.md", "# Guide\n\n" + "token value "*1300 + "\r\nEnd."),
        source("requirements.txt", "example==1.0\n"),
        source("empty.py", ""),
    )
    result = analyze_snapshot(sources)
    assert result == analyze_snapshot(tuple(reversed(sources)))
    assert result.summary["parse_status"] == {"parsed": 4, "syntax_error": 1, "resource_limit": 1, "text": 2}
    assert result.summary["empty_files"] == ["empty.py"]
    assert result.summary["import_modules"] == [".helpers", "math", "os"]
    tokenizer = Tokenizer.from_file(str(Path(snapshot()) / "tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    ids, counts = set(), []
    for file in result.files:
        text = file.source.content
        assert "".join(c.content for c in file.chunks) == text
        cursor = 0
        for c in file.chunks:
            assert c.source == file.source and c.chunk_id not in ids
            ids.add(c.chunk_id)
            assert c.start_offset == cursor and c.end_offset > cursor
            cursor = c.end_offset
            assert c.start_line == source_lines(text[:c.start_offset]+"x")
            assert c.end_line == source_lines(text[:c.end_offset])
            assert c.embedding_input == c.context + c.content
            assert c.token_count == len(tokenizer.encode(c.embedding_input, add_special_tokens=True).ids) <= 512
            counts.append(c.token_count)
    files = {file.source.path: file for file in result.files}
    assert len(files["README.md"].chunks) > 3
    work = [c for c in files["long.py"].chunks if c.symbol.qualified_name == "Long.work"]
    assert len(work) > 3 and all("Long.work" in c.context for c in work)
    assert any(350 <= c.token_count <= 450 for c in work)
    assert files["mixed.py"].structure.symbols[0].start_line == 2
    assert db.get(Snapshot, SCOPE[2]).status == "ingested"
    assert not db.dirty
    print(result.summary, "max tokens", max(counts), "characters", sum(len(s.content) for s in sources))


def test_mixed_snapshot_rejected():
    a = source("a.py", "")
    with pytest.raises(ValueError):
        analyze_snapshot((a, replace(a, path="b.py", snapshot_id=uuid4())))


def test_parenthesized_decorator_and_separators():
    f = source("app.py", "@(\n    wrap\n)\ndef one(): pass\n\n@other\ndef two(): pass\n")
    file, = analyze_snapshot((f,)).files
    assert [(s.start_line, s.end_line) for s in file.structure.symbols] == [(1, 4), (6, 7)]
    assert len(file.chunks) == 2 and "".join(c.content for c in file.chunks) == f.content


def test_same_line_fragments_with_long_context():
    f = source("part/" * 400 + "notes.md", "code " * 2300)
    chunks = analyze_snapshot((f,)).files[0].chunks
    assert len(chunks) == len({c.chunk_id for c in chunks}) > 4
    assert all(c.start_line == c.end_line == 1 and c.token_count <= 512 for c in chunks)
    assert all(c.source.path == f.path and "notes.md" in c.context for c in chunks)
    assert "".join(c.content for c in chunks) == f.content
