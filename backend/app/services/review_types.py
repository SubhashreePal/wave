"""Shared review request and internal graph contracts."""
from enum import StrEnum
from operator import or_
from typing import Annotated, Literal, TypedDict
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..database.vectors import Scope
from .sources import StoredSource

Role = Literal["bug", "security", "quality"]
Tool = Literal["ruff", "bandit"]
Status = Literal["running", "succeeded", "partial", "failed"]


class Severity(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ReviewRequest(Record):
    snapshot_id: UUID


class Location(Record):
    file_path: str = Field(min_length=1, max_length=4096)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)

    @model_validator(mode="after")
    def ordered(self):
        if self.end_line < self.start_line:
            raise ValueError("Reversed lines")
        return self


class Evidence(Location):
    snapshot_id: UUID
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    source_file_id: UUID
    source_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    chunk_ids: tuple[UUID, ...] = Field(min_length=1, max_length=64)
    symbols: tuple[str, ...]
    excerpt: str = Field(repr=False, max_length=1024)
    abbreviated: bool


class Diagnostic(Location):
    analyzer_severity: str
    rule_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,64}$")
    column: int = Field(ge=0)
    message: str = Field(min_length=1, max_length=2048, repr=False)
    recommendation: str = Field(min_length=1, max_length=1024)
    severity: Severity
    confidence: Confidence


class StaticResult(Record):
    tool: Tool
    version: str
    scanned: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = Field(default=(), max_length=100)


class Finding(Record):
    id: UUID
    category: Role
    title: str
    explanation: str = Field(repr=False)
    severity: Severity
    confidence: Confidence
    evidence: Evidence
    recommendation: str
    agent: Role | None = None
    impact: str | None = None
    assessment: Literal["observation", "potential", "investigate"] | None = None
    supporting_quote: str | None = Field(default=None, repr=False)
    origin: Literal["static", "agent"]
    analyzer: Tool | None = None
    analyzer_version: str | None = None
    analyzer_severity: str | None = None
    rule_id: str | None = None
    column: int = Field(ge=0)
    verification_status: Literal["tool_supported", "evidence_supported", "unverified", "rejected"]


class Coverage(Record):
    eligible_python_files: int
    static_scanned_files: int
    ai_reviewed_files: int = 0
    skipped_files: tuple[str, ...]
    failed_agents: tuple[Role, ...] = ()
    ai_omitted_files: tuple[str, ...] = ()
    ai_reviewed_chunks: dict[Role, int] = Field(default_factory=dict)
    eligible_python_chunks: int = 0


class ReviewSummary(Record):
    status: Status
    snapshot_id: UUID
    findings_count: int
    coverage: Coverage
    warnings: tuple[str, ...]


class Budget(Record):
    requests_remaining: int = Field(default=0, ge=0)
    tokens_remaining: int = Field(default=0, ge=0)


class Packet(Record):
    ids: tuple[UUID, ...]
    prompt: str = Field(repr=False)


class Draft(Record):
    id: str
    quote: str
    kind: str
    title: str
    cause: str
    severity: str
    confidence: str
    impact: str
    fix: str


class AgentRun(Record):
    rows: tuple[Draft, ...] = Field(default=(), repr=False)
    error: str | None = None
    tokens: int | None = None
    elapsed_ms: int = 0
    attempted: bool = False


class ReviewInput(TypedDict):
    scope: Scope


class ReviewState(ReviewInput, total=False):
    commit_sha: str
    sources: tuple[StoredSource, ...]
    static_results: tuple[StaticResult, ...]
    findings: tuple[Finding, ...]
    packets: dict[Role, Packet]
    runs: Annotated[dict[Role, AgentRun], or_]
    agent_results: dict[Role, tuple[Finding, ...]]
    status: Status
    errors: tuple[str, ...]
    budget: Budget
    summary: ReviewSummary
