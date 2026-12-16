"""Pure, on-demand source analysis. No database, vector writes or model inference."""
import json
import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from tokenizers import Tokenizer

from ..providers.local import REVISION, snapshot
from .sources import StoredSource
from .structure import Structure, Symbol, inspect_source

VERSION = "source-v1"
LIMIT = 512
TARGET = 440


@lru_cache(maxsize=1)
def _tokenizer() -> Tokenizer:
    tokenizer = Tokenizer.from_file(str(Path(snapshot()) / "tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return tokenizer


def count_tokens(text: str) -> int:
    return len(_tokenizer().encode(text, add_special_tokens=True).ids)


@dataclass(frozen=True)
class Chunk:
    chunk_id: UUID
    source: StoredSource = field(repr=False)
    symbol: Symbol | None
    start_line: int
    end_line: int
    start_offset: int
    end_offset: int
    context: str = field(repr=False)
    token_count: int
    chunker_version: str = VERSION
    tokenizer_revision: str = REVISION

    @property
    def content(self) -> str:
        return self.source.content[self.start_offset:self.end_offset]

    @property
    def embedding_input(self) -> str:
        return self.context + self.content


@dataclass(frozen=True)
class FileAnalysis:
    source: StoredSource
    structure: Structure
    chunks: tuple[Chunk, ...]


@dataclass(frozen=True)
class RepositoryAnalysis:
    files: tuple[FileAnalysis, ...]

    @property
    def summary(self) -> dict:
        return {
            "paths": [f.source.path for f in self.files],
            "languages": dict(Counter(f.source.language for f in self.files)),
            "lines": sum(f.source.line_count for f in self.files),
            "parse_status": dict(Counter(f.structure.status for f in self.files)),
            "symbols": dict(Counter(s.kind for f in self.files for s in f.structure.symbols)),
            "import_modules": sorted({i.module for f in self.files for i in f.structure.imports}),
            "chunks": sum(len(f.chunks) for f in self.files),
            "empty_files": [f.source.path for f in self.files if not f.source.content],
        }


def _regions(structure: Structure, lines: int):
    # Innermost definition owns each line. A class never duplicates its methods.
    stack = []
    cursor = 1
    for symbol in structure.symbols:
        while stack and stack[-1].end_line < symbol.start_line:
            parent = stack.pop()
            if cursor <= parent.end_line:
                yield cursor, parent.end_line, parent
            cursor = parent.end_line + 1
        if cursor < symbol.start_line:
            yield cursor, symbol.start_line - 1, stack[-1] if stack else None
        stack.append(symbol)
        cursor = symbol.start_line
    while stack:
        parent = stack.pop()
        if cursor <= parent.end_line:
            yield cursor, parent.end_line, parent
        cursor = parent.end_line + 1
    if cursor <= lines:
        yield cursor, lines, None


def _context(path: str, symbol: Symbol | None) -> str:
    # Only the synthetic heading is abbreviated. Provenance always retains full names.
    name = f"{symbol.kind} {symbol.qualified_name}" if symbol else "module/text"
    for width in (120, 60, 24):
        heading = f"File: {path[-width:]}\nScope: {name[-width:]}\n"
        if count_tokens(heading) <= 128:
            return heading
    raise ValueError("Context exceeds token budget")


def _cut(text, start, stop, context, boundaries, statements):
    # Cap each candidate to bound work even on extremely long lines. WordPiece
    # counts need not be monotone, so validate the selected slice again below.
    high = min(start + 8192, stop)
    if high == stop and count_tokens(context + text[start:stop]) <= LIMIT:
        return stop
    low = start
    while low < high:
        mid = (high + low + 1) // 2
        if count_tokens(context + text[start:mid]) <= TARGET:
            low = mid
        else:
            high = mid - 1
    for options in (statements, boundaries):
        index = bisect_right(options, low) - 1
        if index >= 0 and options[index] > start:
            end = options[index]
            tokens = count_tokens(context + text[start:end])
            if tokens <= LIMIT and (options is boundaries or tokens >= 350):
                return end
    if text[low-1:low+1] == "\r\n":
        low -= 1
    if low <= start:
        raise ValueError("Cannot fit source fragment")
    return low


def _sections(text, boundaries, structure):
    # Keep blank separators with their adjoining code, preserving every character.
    pending = None
    for first, last, symbol in _regions(structure, len(boundaries) - 1):
        start, stop = boundaries[first - 1], boundaries[last]
        if pending:
            if text[start:stop].isspace():
                pending = pending[0], stop, pending[2]
                continue
            yield pending
        pending = start, stop, symbol
    if pending:
        yield pending


def chunk_uuid(snapshot_id, path, first, last, file_hash, start, end, partial):
    key = [str(snapshot_id), path, first, last, file_hash, VERSION]
    if partial:
        key.extend((start, end))
    return uuid5(NAMESPACE_URL, json.dumps(key, separators=(",", ":")))


def chunks_for(source: StoredSource, structure: Structure):
    text = source.content
    if not text:
        return
    starts = [0] + [m.end() for m in re.finditer(r"\r\n?|\n", text) if m.end() < len(text)]
    boundaries = starts + [len(text)]
    statements = [starts[line-1] for line in structure.statements]
    for start, stop, symbol in _sections(text, boundaries, structure):
        context = _context(source.path, symbol)
        while start < stop:
            end = _cut(text, start, stop, context, boundaries, statements)
            count = count_tokens(context + text[start:end])
            if count > LIMIT:
                raise ValueError("Embedding input exceeds tokenizer limit")
            a, b = bisect_right(starts, start), bisect_right(starts, end - 1)
            # Match Span.point_id for whole lines. Disambiguate fractions of one line.
            identity = chunk_uuid(source.snapshot_id, source.path, a, b, source.content_hash,
                                  start, end, start != starts[a-1] or end != boundaries[b])
            yield Chunk(identity, source, symbol, a, b, start, end, context, count)
            start = end


def analyze_snapshot(sources: tuple[StoredSource, ...]) -> RepositoryAnalysis:
    """Pass detached read_sources results here outside the SQL transaction."""
    scopes = {(s.workspace_id, s.repository_id, s.snapshot_id, s.commit_sha) for s in sources}
    if len(scopes) != 1 or len({s.path for s in sources}) != len(sources):
        raise ValueError("Expected unique paths in one snapshot")
    files = []
    for source in sorted(sources, key=lambda f: f.path):
        structure = inspect_source(source)
        files.append(FileAnalysis(source, structure, tuple(chunks_for(source, structure))))
    return RepositoryAnalysis(tuple(files))
