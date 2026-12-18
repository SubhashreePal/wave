"""Strict single-file unified diffs. No checkout, writes or fuzzy matching."""
import ast
import difflib
import hashlib
import re
from collections import Counter
from dataclasses import dataclass, replace

from . import static_analysis
from .source_policy import SECRET, source_lines
from .sources import StoredSource, blob_hash

HEADER = re.compile(r"@@ -([1-9]\d{0,5})(?:,([1-9]\d{0,5}))? \+([1-9]\d{0,5})(?:,([1-9]\d{0,5}))? @@(?: .*)?", re.ASCII)


class InvalidPatch(ValueError):
    """Fixed reason only."""


def eligible(src: StoredSource):
    raw = src.content.encode()
    if (src.modified or src.language != "Python" or not src.path.endswith(".py")
            or not static_analysis.safe_path(src.path) or static_analysis.selection((src,))[1]
            or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", src.path, re.ASCII)
            or ".git" in src.path.lower().split("/") or "\r" in src.content
            or not raw.endswith(b"\n") or b"\0" in raw or raw.startswith(b"\xef\xbb\xbf")
            or SECRET.search(src.content) or SECRET.search(src.path)
            or blob_hash(raw) != src.blob_sha or hashlib.sha256(raw).hexdigest() != src.content_hash):
        raise InvalidPatch("ineligible_source")


def replacement_diff(src: StoredSource, start: int, end: int, original: str, replacement: str) -> str:
    """One contiguous edit. Keep the final line separator owned by the server."""
    eligible(src)
    if (not 1 <= start <= end <= src.line_count or not original.strip() or not replacement.strip()
            or len(original.encode()) > 1024 or len(replacement.encode()) > 8192
            or original == replacement or "\r" in replacement):
        raise InvalidPatch("invalid_replacement")
    lines = src.content.split("\n")[:-1]
    evidence = "\n".join(lines[start-1:end])
    pos = evidence.find(original)
    if pos < 0:
        raise InvalidPatch("original_mismatch")
    if evidence.find(original, pos+1) != -1:
        raise InvalidPatch("ambiguous_original")
    edited = evidence[:pos] + replacement + evidence[pos+len(original):]
    after = lines[:start-1] + edited.split("\n") + lines[end:]
    diff = "".join(difflib.unified_diff(
        [line+"\n" for line in lines], [line+"\n" for line in after],
        fromfile="a/"+src.path, tofile="b/"+src.path, n=3))
    # Repeated context can move a diff hunk. Require the existing scope checks
    # and byte-for-byte agreement with the intended result before validation.
    if apply_diff(src, diff, start, end) != "\n".join(after)+"\n":
        raise InvalidPatch("replacement_mismatch")
    return diff


def apply_diff(src: StoredSource, diff: str, start: int, end: int) -> str:
    """Accept LF text with nonempty old and new hunk spans. Return a private copy."""
    eligible(src)
    if (not 1 <= start <= end <= src.line_count or len(diff.encode()) > 8192
            or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", diff) or SECRET.search(diff)):
        raise InvalidPatch("invalid_patch")
    lines = diff.removesuffix("\n").split("\n")
    if lines[:2] != ["--- a/" + src.path, "+++ b/" + src.path]:
        raise InvalidPatch("target_mismatch")
    original = [s + "\n" for s in src.content.split("\n")[:-1]]
    out = []
    i, cursor, changed, hunks = 2, 0, 0, 0
    while i < len(lines):
        header = HEADER.fullmatch(lines[i])
        hunks += 1
        if not header or hunks > 4:
            raise InvalidPatch("invalid_header")
        old, removed, new, added = (int(n or 1) for n in header.groups())
        if old <= cursor or old + removed - 1 > len(original):
            raise InvalidPatch("old_range")
        out.extend(original[cursor:old-1])
        cursor = old - 1
        if new != len(out)+1:
            raise InvalidPatch("new_range")
        i += 1
        previous = changed
        replacing = False
        while i < len(lines) and not lines[i].startswith("@@"):
            line = lines[i]
            i += 1
            if not line or line[0] not in " +-" or line.startswith(("--- ", "+++ ")):
                raise InvalidPatch("invalid_body")
            tag, value = line[0], line[1:] + "\n"
            if tag != " ":
                changed += 1
                # A replacement may add lines after consuming the final cited line.
                boundary = end + int(tag == "+" and replacing)
                if changed > 40 or not start-1 <= cursor < boundary:
                    raise InvalidPatch("outside_evidence")
            if tag != "+":
                replacing = tag == "-"
                if cursor >= len(original) or original[cursor] != value:
                    raise InvalidPatch("context_mismatch")
                cursor += 1
            if tag != "-":
                out.append(value)
        if changed == previous or cursor != old-1+removed or len(out) != new-1+added:
            raise InvalidPatch("hunk_counts")
    result = "".join(out + original[cursor:])
    if result == src.content or SECRET.search(result) or static_analysis.selection((replace(src, content=result),))[1]:
        raise InvalidPatch("ineligible_result")
    return result


@dataclass(frozen=True)
class Validation:
    structural: bool
    syntax: bool | None
    reason: str | None = None
    static: str = "not_run"
    removed: tuple[str, ...] = ()
    introduced: tuple[str, ...] = ()
    behavior: str = "unverified"


def _scan(src):
    counts = Counter()
    for tool in ("ruff", "bandit"):
        report = static_analysis.analyze(tool, (src,))
        if report.errors or src.path not in report.scanned:
            return None
        counts.update((d.rule_id, d.message) for d in report.diagnostics)
    return counts


def validate(src: StoredSource, diff: str, start: int, end: int) -> Validation:
    try:
        text = apply_diff(src, diff, start, end)
    except InvalidPatch as exc:
        return Validation(False, None, str(exc))
    try:
        ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, OverflowError, MemoryError):
        return Validation(True, False, "invalid_python")
    before = _scan(src)
    after = _scan(replace(src, content=text, line_count=source_lines(text)))
    if before is None or after is None:
        return Validation(True, True, "analysis_incomplete", "incomplete")
    removed = tuple(sorted(rule for rule, _ in (before-after).elements()))
    added = tuple(sorted(rule for rule, _ in (after-before).elements()))
    status = "new_diagnostics" if added else ("improved" if removed else "unchanged")
    return Validation(True, True, "new_diagnostics" if added else None, status, removed, added)
