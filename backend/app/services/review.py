"""Internal read-only review graph. Specialist execution requires explicit injection."""
import asyncio
import json
import re
from uuid import NAMESPACE_URL, UUID, uuid5

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from sqlalchemy import select

from ..core.errors import ApiError
from ..database.models import CodeChunk
from ..database.vectors import Scope
from . import semantic, specialists, static_analysis
from .review_types import (
    Budget, Coverage, Diagnostic, Evidence, Finding, ReviewInput, ReviewRequest,
    ReviewState, ReviewSummary, StaticResult,
)
from .sources import StoredSource, read_sources


def _sources(db, scope, sha):
    if semantic.ready(db, scope) != sha:
        raise ApiError("SNAPSHOT_NOT_READY")
    return tuple(s for s in read_sources(db, scope.workspace_id, scope.repository_id, scope.snapshot_id)
                 if s.language == "Python")


def _evidence(db, scope, source: StoredSource, item: Diagnostic) -> Evidence:
    # Only Python's three physical line endings advance a citation.
    lines = [0, *(m.end() for m in re.finditer(r"\r\n?|\n", source.content))]
    if lines[-1] != len(source.content):
        lines.append(len(source.content))
    if item.end_line >= len(lines):
        raise LookupError("Invalid evidence range")
    a, b = lines[item.start_line-1], lines[item.end_line]
    chunks = db.scalars(select(CodeChunk).where(
        CodeChunk.snapshot_id == scope.snapshot_id, CodeChunk.source_file_id == source.source_file_id,
        CodeChunk.end_offset > a, CodeChunk.start_offset < b).order_by(CodeChunk.start_offset).limit(65)).all()
    if not chunks or len(chunks) > 64:
        raise LookupError("Unavailable evidence")
    cursor = a
    for chunk in chunks:
        if max(a, chunk.start_offset) != cursor:
            raise LookupError("Incomplete evidence")
        cursor = min(b, chunk.end_offset)
    if cursor != b:
        raise LookupError("Incomplete evidence")
    ids = tuple(c.id for c in chunks)
    semantic.hydrate(db, scope, source.commit_sha, ids)
    text = source.content[a:b]
    return Evidence(snapshot_id=scope.snapshot_id, commit_sha=source.commit_sha,
                    source_file_id=source.source_file_id, source_hash=source.content_hash,
                    file_path=source.path, start_line=item.start_line, end_line=item.end_line,
                    chunk_ids=ids, symbols=tuple(dict.fromkeys(c.symbol for c in chunks if c.symbol)),
                    excerpt=text[:1024], abbreviated=len(text) > 1024)


def _finding(result: StaticResult, item: Diagnostic, evidence: Evidence) -> Finding:
    identity = [str(evidence.snapshot_id), evidence.commit_sha, evidence.file_path, evidence.source_hash,
                result.tool, item.rule_id, item.start_line, item.end_line, item.column, item.message]
    role = "security" if result.tool == "bandit" else (
        "bug" if item.rule_id.startswith("B") or item.rule_id in {"F821", "F823", "F631", "F706"} else "quality")
    return Finding(id=uuid5(NAMESPACE_URL, json.dumps(identity, separators=(",", ":"))),
                   category=role, title=f"{result.tool} {item.rule_id}: {item.message[:120]}",
                   explanation=item.message, severity=item.severity, confidence=item.confidence,
                   evidence=evidence, recommendation=item.recommendation, origin="static",
                   analyzer=result.tool, analyzer_version=result.version, analyzer_severity=item.analyzer_severity,
                   rule_id=item.rule_id, column=item.column, verification_status="tool_supported")


def _normalize(db, state: ReviewState):
    scope = state["scope"]
    current = _sources(db, scope, state["commit_sha"])
    if current != state["sources"]:
        raise ApiError("SNAPSHOT_NOT_READY")
    sources = {s.path: s for s in current}
    scanned = set(sources)
    findings, errors = {}, []
    for result in state["static_results"]:
        scanned.intersection_update(result.scanned)
        errors.extend(f"{result.tool}:{e}" for e in result.errors)
        for item in result.diagnostics:
            try:
                evidence = _evidence(db, scope, sources[item.file_path], item)
            except LookupError:
                errors.append(f"{result.tool}:invalid_evidence")
                scanned.discard(item.file_path)
                continue
            finding = _finding(result, item, evidence)
            findings[finding.id] = finding
    coverage = Coverage(eligible_python_files=len(sources), static_scanned_files=len(scanned),
                        skipped_files=tuple(sorted(set(sources)-scanned)))
    if not sources:
        errors.append("no_python_source")
    partial = errors or coverage.skipped_files
    status = "succeeded" if not partial else (
        "partial" if any(r.scanned for r in state["static_results"]) else "failed")
    ordered = tuple(sorted(findings.values(), key=lambda f: (
        f.evidence.file_path, f.evidence.start_line, f.column, str(f.id))))
    summary = ReviewSummary(status=status, snapshot_id=scope.snapshot_id, findings_count=len(ordered),
                            coverage=coverage, warnings=tuple(dict.fromkeys(errors)))
    semantic.ready(db, scope)
    return {"findings": ordered, "errors": summary.warnings, "status": status, "summary": summary,
            "sources": ()}


def compile_review(transaction, *, team: specialists.Specialists | None = None, on_static=None):
    def validate_snapshot(state: ReviewInput):
        if team and state["scope"] != team.scope:
            raise ApiError("RESOURCE_NOT_FOUND")
        with transaction() as db:
            sha = semantic.ready(db, state["scope"])
        return {"commit_sha": sha, "status": "running", "agent_results": {}, "budget": Budget()}

    def prepare_review_context(state: ReviewState):
        with transaction() as db:
            return {"sources": _sources(db, state["scope"], state["commit_sha"])}

    def static_scan(state: ReviewState):
        return {"static_results": tuple(static_analysis.analyze(tool, state["sources"])
                                        for tool in ("ruff", "bandit"))}

    def normalize_findings(state: ReviewState):
        with transaction() as db:
            result = _normalize(db, state)
            if on_static:
                on_static(db)
            if team:
                result.pop("sources")
            return result

    graph = StateGraph(ReviewState, input_schema=ReviewInput)
    graph.add_node("validate_snapshot", validate_snapshot)
    graph.add_node("prepare_review_context", prepare_review_context)
    graph.add_node("static_analysis", static_scan)
    graph.add_node("normalize_findings", normalize_findings)
    graph.add_edge(START, "validate_snapshot")
    graph.add_edge("validate_snapshot", "prepare_review_context")
    graph.add_edge("prepare_review_context", "static_analysis")
    graph.add_edge("static_analysis", "normalize_findings")
    if team is None:
        graph.add_edge("normalize_findings", END)
        return graph.compile()

    async def select_evidence(state: ReviewState):
        return await specialists.select_packets(transaction, state, team)

    def collect(state: ReviewState):
        return {"runs": {role: state["runs"][role] for role in specialists.ROLES}}

    def validate_evidence(state: ReviewState):
        return specialists.finish(transaction, state, team)

    semaphore, db_lock = asyncio.Semaphore(team.concurrency), asyncio.Lock()
    graph.add_node("select_evidence", select_evidence)
    graph.add_edge("normalize_findings", "select_evidence")
    for role in specialists.ROLES:
        graph.add_node(role, specialists.branch(transaction, team, role, semaphore, db_lock))
        graph.add_edge("select_evidence", role)
    graph.add_node("collect", collect)
    graph.add_edge(list(specialists.ROLES), "collect")
    graph.add_node("validate_evidence", validate_evidence)
    graph.add_edge("collect", "validate_evidence")
    graph.add_edge("validate_evidence", END)
    return graph.compile()


async def run_review(transaction, workspace_id: UUID, repository_id: UUID, request: ReviewRequest,
                     *, team: specialists.Specialists | None = None, on_static=None) -> ReviewState:
    """Pass only a server-authenticated workspace. Never trace repository content."""
    scope = Scope(workspace_id=workspace_id, repository_id=repository_id, snapshot_id=request.snapshot_id)
    with tracing_context(enabled=False):
        graph = compile_review(transaction, team=team, on_static=on_static)
        return await graph.ainvoke({"scope": scope}, {"recursion_limit": 10})
