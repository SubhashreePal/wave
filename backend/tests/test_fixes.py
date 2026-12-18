"""No live provider, GitHub or external database."""
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.errors import ApiError
from app.database.models import Repository, ReviewFinding, SourceFile
from app.providers.base import ProviderError, Result
from app.services import fixes
from app.services.patch_validation import InvalidPatch, apply_diff, validate
from test_ingestion import app, user, take
from test_reports import submit
from test_review import indexed
from test_semantic import worker
from test_sessions import anyio_backend, engine
from test_storage import embeddings, local
from test_structure import source

TEXT = "def calculate(value):\n    return eval(value)\n\n\ndef count(items):\n    return len(items)\n"
PATCH = ("--- a/demo.py\n+++ b/demo.py\n@@ -1,2 +1,2 @@\n def calculate(value):\n"
         "-    return eval(value)\n+    return int(value)\n")


@pytest.mark.parametrize("bad", [
    PATCH.replace("a/demo.py", "/demo.py"), PATCH.replace("b/demo.py", "b/../demo.py"),
    PATCH.replace("demo.py", "other.py"), PATCH.replace("a/demo.py", "/dev/null"),
    PATCH.replace("b/demo.py", "/dev/null"), PATCH.replace("b/demo.py", "b/C:\\demo.py"),
    PATCH.replace("eval(value)", "eval(text)"), PATCH.replace("calculate", "calculate2"),
    PATCH.replace("+1,2", "+2,2"), PATCH.replace("-1,2", "-2,2"), PATCH.replace("+1,2", "+1,3"),
    PATCH.replace("-1,2", "-1,1"), PATCH + PATCH, PATCH + PATCH[PATCH.index("@@"):],
    PATCH + "@@ -6 +6 @@\n-    return len(items)\n+    return 0\n",
    PATCH.replace("-    return eval(value)\n+    return int(value)", "     return eval(value)\n+other = 2").replace("+1,2", "+1,3"),
    PATCH + "GIT binary patch\n", "new mode 120000\n"+PATCH, PATCH + "\0",
    PATCH.replace("int(value)", "eval(value)"), PATCH + "+" + "z"*8192,
    PATCH.replace("int(value)", "int(value) # password=example"),
])
def test_reject_diff(bad):
    with pytest.raises(InvalidPatch):
        apply_diff(source("demo.py", TEXT), bad, 2, 2)


@pytest.mark.parametrize("src", [
    source("../demo.py", TEXT), source("demo.py", TEXT, modified=True),
    source("demo.py", TEXT.replace("\n", "\r\n")), source(".git/demo.py", TEXT),
    replace(source("demo.py", TEXT), content_hash="0"*64),
    replace(source("demo.py", TEXT), blob_sha="0"*40),
])
def test_reject_source(src):
    with pytest.raises(InvalidPatch):
        apply_diff(src, PATCH.replace("demo.py", src.path), 2, 2)


def test_validation_stages():
    src = source("demo.py", TEXT)
    assert apply_diff(src, PATCH, 2, 2) == TEXT.replace("eval(", "int(")
    assert src.content == TEXT
    bad = validate(src, PATCH.replace("int(value)", "("), 2, 2)
    assert bad.structural and not bad.syntax and bad.static == "not_run"
    assert not validate(src, PATCH.replace("+1,2", "+1,4"), 2, 2).structural
    added = validate(src, PATCH.replace("int(value)", "missing(value)"), 2, 2)
    assert added.reason == "new_diagnostics" and "F821" in added.introduced


class Fake:
    model = "openai/gpt-oss-120b"
    client = SimpleNamespace(max_retries=0)
    calls = 0
    limit = 384
    draft = fixes.Replacement(ref="E1", abstain=False, original="    return eval(value)",
                              replacement="    return int(value)", fix="Parse integers", why="Avoid eval",
                        risk="Reject expressions", change="Only integers", assumptions="Decimal input")

    def __init__(self):
        self.policy = SimpleNamespace(retries=0)

    def prompt_bytes(self, schema, system):
        return self.limit

    async def structured(self, prompt, schema, *, system):
        self.calls += 1
        assert "Untrusted" in system and "eval(value)" in prompt and "count(items)" not in prompt
        if isinstance(self.draft, Exception):
            raise self.draft
        return Result(self.draft, 120, 1)


@pytest.fixture
def injected(monkeypatch):
    import test_review
    monkeypatch.setattr(test_review, "BAD", TEXT)


@pytest.fixture
async def target(injected, app, user, worker, indexed):
    await submit(user, indexed)
    await worker.process(take(app))
    with worker.transaction() as db:
        rid = db.scalar(select(ReviewFinding.id).where(ReviewFinding.category == "security"))
        assert rid
    return worker.transaction, indexed.workspace_id, rid


@pytest.mark.anyio
async def test_authorized(target):
    provider = Fake()
    result = await fixes.propose(*target, provider)
    assert result.status == "proposed" and result.affected_files == ("demo.py",)
    assert provider.calls == 1 and result.tokens == 120 and result.evidence_ids
    assert result.validation.removed == ("B307",) and result.validation.behavior == "unverified"
    assert result.verification_status == "tool_supported"
    with target[0]() as db:
        assert db.scalar(select(SourceFile)).sanitized_text == TEXT


@pytest.mark.anyio
async def test_ownership_and_evidence(target):
    transaction, wid, fid = target
    provider = Fake()
    with pytest.raises(ApiError) as error:
        await fixes.propose(transaction, uuid4(), fid, provider)
    assert error.value.code == "RESOURCE_NOT_FOUND"
    with transaction() as db:
        row = db.get(ReviewFinding, fid)
        obs, = row.provenance_json["observations"]
        row.provenance_json = row.provenance_json | {"observations": [
            obs | {"evidence": obs["evidence"] | {"excerpt": "invented"}}]}
    with pytest.raises(InvalidPatch, match="invalid_evidence"):
        await fixes.propose(*target, provider)
    with transaction() as db:
        db.scalar(select(Repository)).active_snapshot_id = None
    with pytest.raises(ApiError):
        await fixes.propose(*target, provider)
    assert provider.calls == 0


@pytest.mark.anyio
async def test_one_shot_and_abstention(target):
    provider = Fake()
    provider.policy.retries = 1
    with pytest.raises(ProviderError, match="invalid_policy"):
        await fixes.propose(*target, provider)
    provider.policy.retries = 0
    provider.limit = 5
    with pytest.raises(ProviderError, match="context_limit"):
        await fixes.propose(*target, provider)
    assert provider.calls == 0
    provider.limit = 384
    provider.draft = ProviderError("timeout")
    with pytest.raises(ProviderError, match="timeout"):
        await fixes.propose(*target, provider)
    assert provider.calls == 1
    provider.draft = Fake.draft.model_copy(update={"ref": "F/unknown"})
    with pytest.raises(ProviderError):
        await fixes.propose(*target, provider)
    provider.draft = Fake.draft.model_copy(update={"abstain": True, "original": "", "replacement": ""})
    result = await fixes.propose(*target, provider)
    assert result.status == "abstained" and not result.affected_files
    provider.draft = Fake.draft.model_copy(update={"original": "def count(items):"})
    result = await fixes.propose(*target, provider)
    assert result.status == "rejected" and result.draft is None and provider.calls == 4


@pytest.mark.anyio
async def test_unverified_and_changed_during_generation(target):
    transaction, wid, fid = target
    with transaction() as db:
        db.get(ReviewFinding, fid).verification_status = "unverified"
    provider = Fake()
    with pytest.raises(InvalidPatch, match="unsupported_finding"):
        await fixes.propose(*target, provider)
    assert provider.calls == 0
    with transaction() as db:
        db.get(ReviewFinding, fid).verification_status = "tool_supported"

    class Stale(Fake):
        async def structured(self, *args, **kwargs):
            with transaction() as db:
                db.scalar(select(Repository)).active_snapshot_id = None
            return await super().structured(*args, **kwargs)

    with pytest.raises(ApiError) as error:
        await fixes.propose(transaction, wid, fid, Stale())
    assert error.value.code == "SNAPSHOT_NOT_READY"


def test_exact_deterministic_multiline_replacement():
    from app.services.patch_validation import replacement_diff

    src = source("demo.py", TEXT)
    args = (src, 2, 2, "    return eval(value)", "    number = int(value)\n    return number")
    diff = replacement_diff(*args)
    assert diff == replacement_diff(*args)
    assert apply_diff(src, diff, 2, 2) == TEXT.replace(args[3], args[4])
    assert src.content == TEXT
    # An identical line elsewhere is neither authorized nor a competing match.
    repeated = source("demo.py", "a = 1\nb = 0\na = 1\n")
    diff = replacement_diff(repeated, 3, 3, "a = 1", "a = 2")
    assert apply_diff(repeated, diff, 3, 3) == "a = 1\nb = 0\na = 2\n"


@pytest.mark.parametrize("original,reason", [
    ("eval( value )", "original_mismatch"),
    ("def calculate(value):", "original_mismatch"),
    ("value", "ambiguous_original"),
    ("aa", "ambiguous_original"),
])
def test_replacement_scope_and_overlap(original, reason):
    from app.services.patch_validation import replacement_diff

    text = "def calculate(value):\n    return eval(value) + value  # aaa\n"
    with pytest.raises(InvalidPatch, match=reason):
        replacement_diff(source("demo.py", text), 2, 2, original, "new")


def test_strict_single_edit_schema():
    from pydantic import ValidationError

    data = Fake.draft.model_dump()
    for extra in ({"diff": PATCH}, {"edits": [data, data]}, {"path": "other.py"}, {"abstain": "false"}):
        with pytest.raises(ValidationError):
            fixes.Replacement.model_validate(data | extra, strict=True)
    schema = fixes.GroqProvider.format_for(fixes.Replacement)["json_schema"]
    assert schema["strict"] and not schema["schema"]["additionalProperties"]
    assert set(schema["schema"]["required"]) == set(data)
