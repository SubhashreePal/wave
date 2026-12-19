"""Only inspect rendered text and AST. No generated files are imported or executed."""
import ast
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.database.models import GeneratedTest, Roadmap, ReviewFinding
from app.providers.adapters import GroqProvider
from app.providers.base import ProviderError, Result
from app.services import learning as learn, pytest_generation as gen
from test_ingestion import app, user, take, REPOS
from test_reports import submit
from test_review import indexed
from test_semantic import worker
from test_sessions import anyio_backend, engine, browser, START, ME
from test_storage import local, embeddings
from test_structure import source

TESTS = "/api/v1/tests"
MAPS = "/api/v1/learning/roadmaps"
PLAN = gen.Cases(abstain=False, assumptions="Inputs are decimal strings.", cases=[
    gen.Case(kind="normal", args='["42"]', expected="42"),
    gen.Case(kind="boundary", args='["0"]', expected="0"),
    gen.Case(kind="exception", args='["bad"]', expected="ValueError")])
FILE = "def parse_integer(text):\n    return int(text)\n"
TARGET = gen.target([source("src/pkg/parser.py", FILE)], "src/pkg/parser.py", "parse_integer")


def test_boolean_expectations_and_case_budget():
    case = gen.Case(kind="normal", args='["1"]', expected="true")
    assert "subject('1') is True" in gen.render(TARGET, PLAN.model_copy(update={"cases": [case]}))
    with pytest.raises(ValueError, match="case_count"):
        gen.render(TARGET, PLAN.model_copy(update={"cases": [case, *PLAN.cases]}))


def test_syntax_import_assertions_and_methods():
    code = gen.render(TARGET, PLAN)
    assert code.startswith("import pytest\nfrom pkg.parser import parse_integer as subject")
    assert len([n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Assert)]) == 2
    assert "pytest.raises(ValueError)" in code
    cls = source("tools.py", "class Parser:\n    def read(self, text):\n        return int(text)\n")
    method = gen.target([cls], cls.path, "Parser.read")
    assert "subject().read('42')" in gen.render(method, PLAN)
    with pytest.raises(ValueError):
        gen.target([cls], cls.path, "Parser.missing")
    assert gen.render(TARGET, gen.Cases(abstain=True, cases=[], assumptions="Unknown")) is None


@pytest.mark.parametrize("fields", [
    {"args": "os.system('bad')"}, {"expected": "open('file')"}, {"expected": "float('nan')"},
    {"args": "[]"}, {"kind": "exception", "expected": "Exception"},
    {"kind": "exception", "expected": "ValueError):\n    import os"}, {"kind": "skip"},
    {"args": "[1,2]"}, {"expected": "subject(42)"}, {"expected": "NaN"},
])
def test_invalid_cases(fields):
    with pytest.raises(ValueError):
        gen.render(TARGET, PLAN.model_copy(update={"cases": [PLAN.cases[0].model_copy(update=fields)]}))


def test_unsupported_and_recurring_priorities():
    def item(category, severity, status="tool_supported"):
        key = str(uuid4())
        obs = {"id": key, "severity": severity, "rule_id": "F821", "verification_status": status}
        return SimpleNamespace(id=uuid4(), verification_status=status, category=category,
                               provenance_json={"observations": [obs]}, dedup_key=key)
    bug = item("bug", "medium")
    rows = [bug, bug, item("bug", "high"), item("quality", "low"), item("quality", "info"),
            item("security", "high", "rejected"), item("security", "high", "unverified")]
    topics = learn.priorities(rows)
    assert topics == learn.priorities(reversed(rows))
    assert [(t["category"], t["priority"], t["count"]) for t in topics] == [("bug", 5, 2), ("quality", 2, 2)]
    assert topics[0]["recurring"] == ["Undefined names"]
    assert str(bug.id) in topics[0]["supporting_finding_ids"]
    assert learn.priorities(rows[-2:]) == []


@pytest.mark.parametrize("value", ["12 findings", "https://example.invalid", "Your ability is poor", "ID-123"])
def test_fabricated_claim(value):
    lesson = learn.Lesson(category="bug", concept=value, objective="Reason about inputs", exercise="Try a guard")
    with pytest.raises(ValueError):
        learn.explain([{"category": "bug"}], learn.Lessons(lessons=[lesson]))
    with pytest.raises(ValueError):
        learn.explain([{"category": "quality"}], learn.Lessons(lessons=[lesson]))


def wire(plan):
    return gen.WireCases(abstain=plan.abstain, assumptions=plan.assumptions, cases=[
        gen.WireCase(kind=c.kind, args_json=c.args, result_json="" if c.kind == "exception" else c.expected,
                     raises=c.expected if c.kind == "exception" else "") for c in plan.cases])


class Provider:
    model = "openai/gpt-oss-120b"
    client = SimpleNamespace(max_retries=0)
    policy = SimpleNamespace(retries=0, budget=SimpleNamespace(tokens_per_slot=1536))
    context, output = 1536, 384
    format_for = staticmethod(GroqProvider.format_for)
    prompt_bytes = GroqProvider.prompt_bytes
    calls = 0
    fail = False

    async def structured(self, prompt, schema, *, system):
        self.calls += 1
        assert "Untrusted" in system
        if self.fail:
            raise ProviderError("timeout")
        if schema is gen.WireCases:
            assert json.loads(prompt)["symbol"] == "parse_integer"
            return Result(wire(PLAN), 100, 1)
        return Result(schema(lessons=[learn.Lesson(category=t["category"], concept="Check the inputs",
                      exercise="Write a guard", objective="Understand validation") for t in json.loads(prompt)]), 80, 1)


@pytest.fixture
def synthetic(monkeypatch):
    import test_review
    monkeypatch.setattr(test_review, "BAD", FILE + "\nimport os\n")


@pytest.fixture
async def authorized(synthetic, indexed, app, worker, user):
    data = {"file_path": "demo.py", "symbol_name": "parse_integer", "snapshot_id": str(indexed.snapshot_id)}
    assert (await user.post(TESTS, json=data)).status_code == 403
    app.state.artifact_scope = worker.artifact_scope = indexed
    worker.artifact_provider = Provider()
    return data


@pytest.mark.anyio
async def test_generation_and_cleanup(authorized, indexed, user, worker, app):
    headers = {"Idempotency-Key": "artifact"}
    receipt = await user.post(TESTS, json=authorized, headers=headers)
    assert receipt.status_code == 202, receipt.text
    assert (await user.post(TESTS, json=authorized, headers=headers)).json() == receipt.json()
    path = TESTS + "/" + receipt.json()["test_id"]
    assert (await user.get(path+"/download")).status_code == 422
    await worker.process(take(app))
    info = (await user.get(path)).json()
    assert info["status"] == "generated" and info["syntax_status"] == "valid", info
    assert info["execution_status"] == "not_run" and info["assumptions"] == [PLAN.assumptions]
    file = await user.get(path+"/download")
    assert file.text == info["code"] and info["suggested_filename"] in file.headers["Content-Disposition"]
    async with browser(app) as other:
        assert (await other.get(path)).status_code == 401
        await other.post(START)
        assert (await other.get(path+"/download")).status_code == 404
        assert (await other.post(TESTS, json=authorized)).status_code == 404
    with worker.transaction() as db:
        db.scalar(select(GeneratedTest)).code = "import os"
    assert (await user.get(path+"/download")).status_code == 422
    await user.delete(f"{REPOS}/{indexed.repository_id}")
    await worker.process(take(app))
    with worker.transaction() as db:
        assert not db.scalar(select(GeneratedTest))


@pytest.mark.anyio
async def test_partial_and_empty_roadmap(authorized, indexed, user, worker, app):
    receipt = await submit(user, indexed)
    await worker.process(take(app))
    data = {"review_id": receipt["review_id"]}
    result = await user.post(MAPS, json=data)
    assert result.status_code == 202, result.text
    path = MAPS + "/" + result.json()["roadmap_id"]
    await worker.process(take(app))
    roadmap = (await user.get(path)).json()
    assert roadmap["partial_review"] and roadmap["warnings"], roadmap
    topic, = roadmap["topics"]
    with worker.transaction() as db:
        row = db.scalar(select(ReviewFinding))
        assert topic["supporting_finding_ids"] == [str(row.id)] and topic["priority"] == 1
        record = db.scalar(select(Roadmap))
        record.topics_json = {"items": [topic | {"supporting_finding_ids": [str(uuid4())]}]}
    assert (await user.get(path)).status_code == 422
    async with browser(app) as other:
        await other.post(START)
        assert (await other.get(path)).status_code == 404
        assert (await other.post(MAPS, json=data)).status_code == 404
    with worker.transaction() as db:
        db.scalar(select(ReviewFinding)).verification_status = "unverified"
    app.state.artifact_scope = None
    empty = await user.post(MAPS, json=data)
    await worker.process(take(app))
    info = (await user.get(MAPS+"/"+empty.json()["roadmap_id"])).json()
    assert info["topics"] == [] and info["status"] == "empty" and worker.artifact_provider.calls == 1
    await user.delete(ME)
    await worker.process(take(app))
    with worker.transaction() as db:
        assert not db.scalar(select(Roadmap))


@pytest.mark.anyio
async def test_failure(authorized, app, user, worker):
    worker.artifact_provider.fail = True
    row = (await user.post(TESTS, json=authorized)).json()
    await worker.process(take(app))
    path = TESTS+"/"+row["test_id"]
    assert (await user.get(path)).json()["status"] == "failed"
    assert (await user.get(path+"/download")).status_code == 422
    assert worker.artifact_provider.calls == 1


@pytest.mark.anyio
async def test_invalid_case_diagnostics(authorized, app, user, worker):
    async def bad_case(prompt, schema, *, system):
        case = PLAN.cases[0].model_copy(update={"args": "private invalid input"})
        return Result(wire(PLAN.model_copy(update={"cases": [case]})), 125, 1)

    worker.artifact_provider.structured = bad_case
    receipt = (await user.post(TESTS, json=authorized)).json()
    await worker.process(take(app))
    info = (await user.get(TESTS+"/"+receipt["test_id"])).json()
    assert info["validation"] == {"reason": "invalid_json_literal"}
    assert info["status"] == "failed" and info["code"] is None
    assert "private invalid input" not in str(info)


@pytest.mark.anyio
async def test_provider_wire_contract(monkeypatch):
    from app.services.artifacts import request

    mock = Provider()
    prompt, schema, system = request("tests", TARGET, mock)
    fmt = mock.format_for(schema)
    contract = fmt["json_schema"]["schema"]
    nested = contract["properties"]["cases"]["items"]
    assert fmt["json_schema"]["strict"]
    for node in (contract, nested):
        assert not node["additionalProperties"] and set(node["required"]) == set(node["properties"])
    assert len(prompt.encode()) <= mock.prompt_bytes(schema, system)
    payload = wire(PLAN).model_dump()

    async def reply(text, response_format, instructions):
        assert response_format == fmt and instructions == system
        return Result(json.dumps(payload), 100, 1)

    adapter = GroqProvider(SimpleNamespace(), SimpleNamespace(llm_model=mock.model,
        llm_max_output_tokens=384, llm_max_context_tokens=1536), mock.policy)
    monkeypatch.setattr(adapter, "_generate", reply)

    async def parse():
        return (await adapter.structured(prompt, schema, system=system)).value

    assert gen.render(TARGET, gen.normalize(await parse())) == gen.render(TARGET, PLAN)
    good = payload["cases"][0]
    for malformed in (good | {"args_json": ["42"]}, good | {"result_json": 42}, good | {"kind": "error"},
                      good | {"symbol": "other"}, {k: v for k, v in good.items() if k != "raises"}):
        payload["cases"] = [malformed]
        with pytest.raises(ProviderError, match="invalid_structured_response"):
            await parse()


@pytest.mark.parametrize("kind,result,raises", [
    ("normal", "true", "TypeError"), ("boundary", "", ""), ("exception", "null", "ValueError"),
    ("exception", "", ""), ("exception", "", '"ValueError"'), ("exception", "", "ValueError()"),
    ("normal", "unquoted", ""), ("normal", '{"a":0,"a":1}', ""),
])
def test_wire_rejects_ambiguous_values(kind, result, raises):
    reply = gen.WireCases(abstain=False, assumptions="Example", cases=[
        gen.WireCase(kind=kind, args_json='["a"]', result_json=result, raises=raises)])
    with pytest.raises(ValueError):
        gen.render(TARGET, gen.normalize(reply))


def test_string_and_null_results_are_literals():
    plan = gen.WireCases(abstain=False, assumptions="Example", cases=[
        gen.WireCase(kind="normal", args_json='["a"]', result_json='"hello"', raises=""),
        gen.WireCase(kind="boundary", args_json="[null]", result_json="null", raises="")])
    code = gen.render(TARGET, gen.normalize(plan))
    assert "subject('a') == 'hello'" in code and "subject(None) is None" in code


@pytest.mark.parametrize("suffix", ["parse_integer = other", "from x import parse_integer", "import x as parse_integer"])
def test_shadowed_target(suffix):
    with pytest.raises(ValueError, match="ambiguous_symbol"):
        gen.target([source("demo.py", FILE+suffix)], "demo.py", "parse_integer")


@pytest.fixture
def combined_source(monkeypatch):
    import test_review
    from test_fixes import TEXT
    monkeypatch.setattr(test_review, "BAD", TEXT + "\n" + FILE)


@pytest.mark.anyio
async def test_day_five_flow(combined_source, indexed, app, worker, user):
    from app.database.models import Patch, SourceFile
    from app.services.approval import saver
    from test_fixes import Fake, TEXT
    from test_patches import upstream
    scope = indexed
    app.state.fix_scope = app.state.artifact_scope = worker.fix_scope = worker.artifact_scope = scope
    app.state.freshness_transport = upstream()
    worker.fix_provider, worker.artifact_provider = Fake(), Provider()
    review = await submit(user, scope)
    await worker.process(take(app))
    reviews = "/api/v1/reviews/" + review["review_id"]
    issue, = (await user.get(reviews+"/findings")).json()["items"]
    receipt = await user.post("/api/v1/fixes", json={"finding_id": issue["id"]})
    patch = "/api/v1/fixes/" + receipt.json()["patch_id"]
    await worker.process(take(app))
    preview = (await user.get(patch)).json()
    assert preview["approval_status"] == "pending"
    assert (await user.get(patch+"/download")).status_code == 409
    decision = {"patch_digest": preview["patch_digest"]}
    assert (await user.post(patch+"/approve", json=decision)).status_code == 200
    assert (await user.get(patch+"/download")).text == preview["diff"]
    app.state.freshness_transport = upstream("c"*40)
    assert (await user.get(patch+"/download")).status_code == 409
    data = {"snapshot_id": str(scope.snapshot_id), "file_path": "demo.py", "symbol_name": "parse_integer"}
    generated = (await user.post(TESTS, json=data)).json()
    await worker.process(take(app))
    download = TESTS+"/"+generated["test_id"]+"/download"
    assert "pytest.raises(ValueError)" in (await user.get(download)).text
    roadmap = (await user.post(MAPS, json={"review_id": review["review_id"]})).json()
    await worker.process(take(app))
    link = MAPS+"/"+roadmap["roadmap_id"]
    topic, = (await user.get(link)).json()["topics"]
    assert topic["supporting_finding_ids"] == [issue["id"]]
    async with browser(app) as other:
        await other.post(START)
        for url in (download, patch, link):
            assert (await other.get(url)).status_code == 404
        with worker.transaction() as db:
            assert db.scalar(select(SourceFile)).sanitized_text == TEXT + "\n" + FILE
            thread = db.scalar(select(Patch.graph_thread_id))
        await user.delete(ME)
        await worker.process(take(app))
        assert (await other.get(ME)).status_code == 200
        with worker.transaction() as db:
            for model in (Patch, Roadmap, GeneratedTest, SourceFile):
                assert not db.scalar(select(model.id))
            assert not saver(db).get({"configurable": {"thread_id": thread}})


@pytest.mark.anyio
async def test_schema_failure_has_safe_job_reason(authorized, app, worker, user):
    async def malformed(*args, **kwargs):
        raise ProviderError("invalid_structured_response")

    worker.artifact_provider.structured = malformed
    receipt = (await user.post(TESTS, json=authorized)).json()
    await worker.process(take(app))
    job = (await user.get("/api/v1/jobs/"+receipt["job_id"])).json()
    assert job["error"]["code"] == "VALIDATION_ERROR"
    assert job["error"]["details"] == {"reason": "invalid_structured_response"}
    assert (await user.get(TESTS+"/"+receipt["test_id"]+"/download")).status_code == 422
