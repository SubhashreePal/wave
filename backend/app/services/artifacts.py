"""Leased test and learning jobs. Only scoped providers may generate content."""
import json
from datetime import timedelta

from sqlalchemy import delete, select

from ..core.errors import ApiError
from ..database.models import GeneratedTest, IdempotencyKey, Roadmap, Snapshot
from ..database.vectors import Scope
from ..providers.base import ProviderError
from . import admission, jobs, learning, reports, semantic, pytest_generation
from . import ingestion as ops
from .source_policy import SECRET
from .sources import read_sources

MODELS = {"tests": GeneratedTest, "roadmap": Roadmap}


def scope_for(db, wid, sid):
    snap = jobs.require(db.scalar(jobs.snapshots(wid).where(Snapshot.id == sid)))
    scope = Scope(workspace_id=wid, repository_id=snap.repository_id, snapshot_id=sid)
    semantic.ready(db, scope)
    return scope


def target_for(db, scope, path, symbol):
    sources = read_sources(db, scope.workspace_id, scope.repository_id, scope.snapshot_id)
    try:
        return pytest_generation.target(sources, path, symbol)
    except (ValueError, SyntaxError, RecursionError):
        raise ApiError("VALIDATION_ERROR") from None


def submit(db, wid, kind, body, allowed, key):
    review = reports.detail(db, wid, body.review_id) if kind == "roadmap" else None
    sid = review["snapshot_id"] if review else body.snapshot_id
    scope = scope_for(db, wid, sid)
    now = jobs.utcnow()
    if key:
        hashed, digest = admission.digest(key), admission.digest(body.model_dump_json())
        cached = db.get(IdempotencyKey, (wid, kind, hashed))
        if cached and jobs.as_utc(cached.expires_at) > now:
            if cached.body_digest != digest:
                raise ApiError("IDEMPOTENCY_CONFLICT")
            return cached.result_json
        db.execute(delete(IdempotencyKey).where(IdempotencyKey.workspace_id == wid,
                                               IdempotencyKey.expires_at <= now))
    if review:
        if review["status"] not in ("partial", "succeeded"):
            raise ApiError("SNAPSHOT_NOT_READY")
        if allowed != scope and learning.calculate(db, scope, review):
            raise ApiError("LIVE_ACCESS_REQUIRED")
        row = Roadmap(review_id=review["id"], partial_review=review["status"] == "partial")
        field = "roadmap_id"
    else:
        if allowed != scope:
            raise ApiError("LIVE_ACCESS_REQUIRED")
        t = target_for(db, scope, body.file_path, body.symbol_name)
        row = GeneratedTest(source_file_id=t.file_id, source_hash=t.source_hash, blob_sha=t.blob_sha,
                            file_path=t.path, symbol=t.symbol, start_line=t.start, end_line=t.end)
        field = "test_id"
    job = jobs.create_job(db, wid, kind, sid)
    row.job_id, row.snapshot_id, row.commit_sha = job.id, sid, db.get(Snapshot, sid).commit_sha
    db.add(row)
    db.flush()
    receipt = {field: str(row.id), "job_id": str(job.id)}
    if key:
        db.add(IdempotencyKey(workspace_id=wid, repository_id=scope.repository_id, route=kind,
                              key=hashed, body_digest=digest, result_json=receipt, expires_at=now+timedelta(hours=24)))
    return receipt


def owned(db, wid, model, rid):
    return jobs.require(db.scalar(select(model).where(
        model.id == rid, model.snapshot_id.in_(jobs.snapshots(wid).with_only_columns(Snapshot.id)))))


def inputs(db, wid, row):
    scope = scope_for(db, wid, row.snapshot_id)
    if db.get(Snapshot, row.snapshot_id).commit_sha != row.commit_sha:
        raise ApiError("SNAPSHOT_STALE")
    if isinstance(row, GeneratedTest):
        t = target_for(db, scope, row.file_path, row.symbol)
        if (t.file_id, t.source_hash, t.blob_sha, t.start, t.end) != (
                row.source_file_id, row.source_hash, row.blob_sha, row.start_line, row.end_line):
            raise ApiError("SNAPSHOT_STALE")
        return scope, t
    review = reports.detail(db, wid, row.review_id)
    if review["snapshot_id"] != row.snapshot_id or review["status"] != ("partial" if row.partial_review else "succeeded"):
        raise ApiError("SNAPSHOT_STALE")
    return scope, learning.calculate(db, scope, review)


def by_job(db, job):
    model = MODELS[job.type]
    return db.scalar(select(model).where(model.job_id == job.id, model.snapshot_id == job.snapshot_id))


def fail(db, job, code, reason=None):
    row = by_job(db, job)
    if row:
        row.status, row.warnings_json = "failed", {"items": [reason or code]}
    job.status = job.stage = "failed"
    job.lease_owner = job.lease_until = None
    job.error_json = ops.error(code, False, {"reason": reason} if reason else {})


def begin(db, ticket):
    job = ops.fence(db, ticket)
    row = jobs.require(by_job(db, job))
    job.stage = row.status = "generating"
    return inputs(db, ticket.workspace, row)


def request(kind, data, provider):
    if (not provider or provider.model != "openai/gpt-oss-120b"
            or provider.policy.retries or provider.client.max_retries):
        raise ApiError("LIVE_ACCESS_REQUIRED")
    if kind == "tests":
        system, schema = pytest_generation.SYSTEM, pytest_generation.WireCases
        payload = {"symbol": data.symbol, "source": data.source}
    else:
        system, schema = learning.SYSTEM, learning.Lessons
        payload = [{"category": t["category"], "priority": t["priority"],
                    "concern": next(iter(t["concerns"]))} for t in data]
    prompt = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if SECRET.search(prompt) or len(prompt.encode()) > min(1024, provider.prompt_bytes(schema, system)):
        raise ProviderError("context_limit")
    return prompt, schema, system


def publish(db, ticket, original, response):
    job = ops.fence(db, ticket)
    row = jobs.require(by_job(db, job))
    if inputs(db, ticket.workspace, row) != original:
        raise ApiError("SNAPSHOT_STALE")
    _, data = original
    row.tokens = response.tokens if response else None
    row.status = "generated"
    warnings = []
    if ticket.kind == "tests":
        try:
            plan = pytest_generation.normalize(pytest_generation.WireCases.model_validate(response.value, strict=True))
            code = pytest_generation.render(data, plan)
        except (ValueError, SyntaxError) as exc:
            # Preserve safe fixed diagnostics, never provider content or parser messages.
            reasons = {"invalid_exception_fields", "invalid_result_fields", "invalid_expected_json",
                       "unsafe_literal", "literal_limit", "invalid_json_literal", "invalid_arguments",
                       "missing_or_sensitive_assumptions", "inconsistent_abstention", "case_count",
                       "duplicate_input", "unsafe_exception", "unsafe_code", "import_mismatch",
                       "invalid_tests", "missing_assertion", "wrong_target"}
            reason = str(exc) if str(exc) in reasons else "invalid_generated_syntax"
            row.validation_json = {"reason": reason}
            fail(db, job, "VALIDATION_ERROR", reason)
            return
        row.assumptions_json = {"items": [plan.assumptions]}
        row.code = code
        if code:
            row.syntax_status = "valid"
            row.validation_json = {"cases": [c.model_dump() for c in plan.cases], "target": data.call,
                                   "module": data.module, "syntax": True}
            warnings.append("Generated and syntax checked only. Review assumptions before use.")
        else:
            row.status = "abstained"
            warnings.append("Insufficient evidence for a test.")
    else:
        topics = learning.explain(data, learning.Lessons.model_validate(response.value, strict=True)) if data else []
        row.topics_json = {"items": topics}
        if not topics:
            row.status = "empty"
            warnings.append("No supported findings are available for learning priorities.")
        if row.partial_review:
            warnings.append("Partial review. Unexamined code may contain other concerns.")
    row.warnings_json = {"items": warnings}
    ops.fence(db, ticket)
    ops.finish(job, {"type": "test" if ticket.kind == "tests" else "roadmap", "id": str(row.id)})


async def run(worker, ticket):
    original = await worker.call(begin, ticket)
    scope, data = original
    response = None
    if data:
        if scope != worker.artifact_scope:
            raise ApiError("LIVE_ACCESS_REQUIRED")
        provider = worker.artifact_provider
        prompt, schema, system = request(ticket.kind, data, provider)
        response = await provider.structured(prompt, schema, system=system)
    await worker.call(publish, ticket, original, response)


def get_test(db, wid, rid):
    row = owned(db, wid, GeneratedTest, rid)
    _, target = inputs(db, wid, row)
    if row.status == "generated":
        plan = pytest_generation.Cases(abstain=False, assumptions=row.assumptions_json["items"][0],
                                     cases=row.validation_json["cases"])
        if row.syntax_status != "valid" or pytest_generation.render(target, plan) != row.code:
            raise ApiError("VALIDATION_ERROR")
    return dict(test_id=row.id, job_id=row.job_id, snapshot_id=row.snapshot_id, status=row.status,
                file_path=row.file_path, symbol_name=row.symbol, commit_sha=row.commit_sha,
                source_file_id=row.source_file_id, source_hash=row.source_hash, blob_sha=row.blob_sha,
                start_line=row.start_line, end_line=row.end_line, suggested_filename=f"test_wave_{row.id.hex}.py",
                code=row.code if row.status == "generated" else None, syntax_status=row.syntax_status,
                execution_status=row.execution_status, assumptions=row.assumptions_json.get("items", []),
                validation=row.validation_json, warnings=row.warnings_json.get("items", []))


def get_roadmap(db, wid, rid):
    row = owned(db, wid, Roadmap, rid)
    _, facts = inputs(db, wid, row)
    topics = row.topics_json.get("items", [])
    if row.status in ("generated", "empty"):
        lessons = learning.Lessons(lessons=[learning.Lesson(category=t["category"], concept=t["concept"],
                                   exercise=t["exercise"], objective=t["learning_objective"]) for t in topics])
        if learning.explain(facts, lessons) != topics:
            raise ApiError("VALIDATION_ERROR")
    return dict(id=row.id, snapshot_id=row.snapshot_id, review_id=row.review_id, job_id=row.job_id,
                commit_sha=row.commit_sha, status=row.status, partial_review=row.partial_review,
                topics=topics, warnings=row.warnings_json.get("items", []))
