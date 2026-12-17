"""Only generated, flat filenames enter the analyzer working directory."""
import json
import os
import re
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Thread
from time import monotonic

import psutil

from .review_types import Diagnostic, StaticResult, Tool
from .sources import StoredSource

MAX_FILES = 50
MAX_BYTES = 512 * 1024
MAX_OUTPUT = 1024 * 1024
MAX_RSS = 256 * 1024 * 1024
TIMEOUT = 12
_SLOT = BoundedSemaphore(1)
_COOKIE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


class AnalyzerError(Exception):
    """Only safe reason codes leave the subprocess boundary."""


def safe_path(path: str) -> bool:
    return (path.lower().endswith((".py", ".pyi")) and len(path) <= 4096
            and all(part not in ("", ".", "..") and not part.endswith((" ", "."))
                    and not (os.name == "nt" and os.path.isreserved(part)) for part in path.split("/"))
            and not re.search(r'[\x00-\x1f\\:<>|?*"]', path))


def selection(sources):
    selected, errors = [], []
    size = 0
    for src in sources:
        if not src.sanitized or not safe_path(src.path):
            errors.append("unsafe_source")
            continue
        if not src.content.strip():
            errors.append("empty_source")
            continue
        # Bandit tokenizes bytes. Never let a coding declaration reinterpret stored UTF-8.
        head = src.content.replace("\r\n", "\n").replace("\r", "\n").split("\n", 2)[:2]
        if any((match := _COOKIE.match(line)) and match[1].lower() not in ("utf8", "utf-8") for line in head):
            errors.append("unsupported_encoding")
            continue
        length = len(src.content.encode())
        if len(selected) >= MAX_FILES or size + length > MAX_BYTES or length > 102400:
            errors.append("source_limit")
            continue
        selected.append(src)
        size += length
    return selected, tuple(dict.fromkeys(errors))


def _command(tool, names):
    if tool == "ruff":
        executable = Path(sys.executable).with_name("ruff.exe" if os.name == "nt" else "ruff")
        return [str(executable), "check", "--isolated", "--no-cache", "--no-fix", "--ignore-noqa",
                "--no-respect-gitignore", "--target-version", "py314", "--select", "E9,F,B",
                "--output-format", "json", "--", *names]
    if tool != "bandit":
        raise AnalyzerError("unknown_tool")
    return [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).with_name("_bandit_runner.py")),
            "-q", "--ignore-nosec", "-f", "json", *names]


def _run(command, root):
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
    env.update(HOME=str(root), USERPROFILE=str(root), TMP=str(root), TEMP=str(root), TMPDIR=str(root),
               RAYON_NUM_THREADS="1")
    with subprocess.Popen(command, cwd=root, env=env, shell=False, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        output = bytearray()
        reader = Thread(target=lambda: output.extend(proc.stdout.read(MAX_OUTPUT + 1)), daemon=True)
        deadline = monotonic() + TIMEOUT
        children = []
        reader.start()
        try:
            while proc.poll() is None:
                if len(output) > MAX_OUTPUT:
                    raise AnalyzerError("output_limit")
                if monotonic() >= deadline:
                    raise AnalyzerError("timeout")
                try:
                    parent = psutil.Process(proc.pid)
                    children = parent.children(recursive=True)
                    if sum(p.memory_info().rss for p in [parent, *children]) > MAX_RSS:
                        raise AnalyzerError("memory_limit")
                except psutil.NoSuchProcess:
                    pass
                try:
                    proc.wait(timeout=.04)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                # Windows' venv redirector may have spawned the actual interpreter
                # after the last sample. Refresh before terminating the launch chain.
                try:
                    children = psutil.Process(proc.pid).children(recursive=True)
                except psutil.Error:
                    pass
                for child in children:
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                proc.kill()
                proc.wait()
            reader.join()
        if len(output) > MAX_OUTPUT:
            raise AnalyzerError("output_limit")
        if proc.returncode not in (0, 1):
            raise AnalyzerError("process_failed")
        return json.loads(output), proc.returncode


def _diagnostic(tool, row, src):
    if tool == "ruff":
        rule = row["code"]
        start = row["location"]["row"]
        end = row["end_location"]["row"] - int(row["end_location"]["column"] == 1
                                                 and row["end_location"]["row"] > start)
        column = row["location"]["column"]
        message = row["message"]
        severity = "medium" if rule in ("F821", "F823", "F631", "F706") else "low"
        native = row["severity"]
        confidence = "unknown"
        recommendation = (row.get("fix") or {}).get("message") or "Inspect the reported expression and Ruff rule."
    else:
        rule = row["test_id"]
        start = row["line_number"]
        end = max(row["line_range"] or [start])
        column = row["col_offset"] + 1
        message = row["issue_text"]
        native = row["issue_severity"]
        severity = native.lower()
        confidence = row["issue_confidence"].lower()
        recommendation = "Check reachability and inputs against Bandit " + rule + " before changing the code."
    if not 1 <= start <= end <= src.line_count:
        raise AnalyzerError("invalid_range")
    return Diagnostic(file_path=src.path, start_line=start, end_line=end, column=column,
                      rule_id=rule, message=message, recommendation=recommendation,
                      severity=severity, confidence=confidence, analyzer_severity=native)


def _parse(tool, root, mapping, report, exit_code):
    aliases = {str(root / name): src for name, src in mapping.items()}

    aliases.update({os.path.join(".", name): src for name, src in mapping.items()})

    def resolve(name):
        # Output paths are lookup keys only. Never open a path returned by a tool.
        src = mapping.get(name) or aliases.get(name)
        if not src:
            raise AnalyzerError("unexpected_path")
        return src

    scanned = {s.path for s in mapping.values()}
    errors, diagnostics = [], []
    if tool == "bandit":
        rows = report["results"]
        measured = {resolve(k).path for k in report["metrics"] if k != "_totals"}
        scanned.intersection_update(measured)
        for error in report["errors"]:
            scanned.discard(resolve(error["filename"]).path)
        if len(scanned) != len(mapping):
            errors.append("file_error")
    else:
        rows = report
    if not isinstance(rows, list) or (exit_code == 1 and not rows and not errors):
        raise AnalyzerError("invalid_report")
    for row in rows:
        src = resolve(row["filename"])
        if tool == "ruff" and row["code"] in ("invalid-syntax", "E902", "E999"):
            scanned.discard(src.path)
            errors.append("file_error")
            continue
        if len(diagnostics) == 100:
            errors.append("finding_limit")
            continue
        diagnostics.append(_diagnostic(tool, row, src))
    return dict(scanned=tuple(sorted(scanned)), errors=tuple(dict.fromkeys(errors)),
                diagnostics=tuple(d for d in diagnostics if d.file_path in scanned))


def analyze(tool: Tool, sources: tuple[StoredSource, ...]) -> StaticResult:
    selected, errors = selection(sources)
    try:
        metadata = dict(tool=tool, version=version(tool))
    except PackageNotFoundError:
        return StaticResult(tool=tool, version="unavailable", errors=("process_unavailable",))
    if not selected:
        return StaticResult(**metadata, errors=errors)
    if not _SLOT.acquire(timeout=TIMEOUT):
        return StaticResult(**metadata, errors=("busy",))
    try:
        with TemporaryDirectory(prefix="wave-review-") as folder:
            root = Path(folder).resolve(strict=True)
            mapping = {}
            for i, src in enumerate(selected):
                name = f"source_{i:03}.py"
                target = root / name
                if target.is_symlink() or target.resolve().parent != root:
                    raise AnalyzerError("unsafe_path")
                with target.open("xb") as stream:
                    stream.write(src.content.replace("\r\n", "\n").replace("\r", "\n").encode())
                mapping[name] = src
            report, code = _run(_command(tool, list(mapping)), root)
            result = _parse(tool, root, mapping, report, code)
            result["errors"] += errors
            return StaticResult(**metadata, **result)
    except AnalyzerError as exc:
        reason = str(exc)
    except (OSError, psutil.Error):
        reason = "process_unavailable"
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
        reason = "invalid_report"
    finally:
        _SLOT.release()
    return StaticResult(**metadata, errors=(reason,))
