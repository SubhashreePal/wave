from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class Readiness(BaseModel):
    status: Literal["ready", "unavailable"]
    checks: dict[str, Literal["ok", "unavailable"]]


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Unlock(StrictBody):
    access_code: SecretStr = Field(min_length=1, max_length=256, repr=False)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    snapshot_id: UUID
    question: str = Field(min_length=1, max_length=2000, repr=False)
    conversation_id: UUID | None = None


class ChatReceipt(BaseModel):
    job_id: UUID
    conversation_id: UUID


class Citation(BaseModel):
    chunk_id: UUID
    snapshot_id: UUID
    commit_sha: str
    file_path: str
    symbol: str | None
    start_line: int
    end_line: int
    start_offset: int
    end_offset: int
    url: str


class ChatMessage(BaseModel):
    id: UUID
    created_at: datetime
    snapshot_id: UUID
    role: Literal["user", "assistant"]
    answer: str
    grounding_status: Literal["cited", "insufficient_evidence"] | None
    citations: list[Citation]
    warnings: list[str]


class MessagePage(BaseModel):
    items: list[ChatMessage]
    next_cursor: UUID | None


class SessionCreated(BaseModel):
    workspace_id: UUID
    expires_at: datetime


class SessionInfo(SessionCreated):
    live_enabled: bool


class Revoked(BaseModel):
    job_id: UUID
    status: Literal["queued"]


class SnapshotSummary(BaseModel):
    id: UUID
    created_at: datetime
    commit_sha: str | None
    branch: str | None
    semantic_indexed: bool = Field(default=False, description="Ingested source alone has no semantic index.")
    status: str


class SnapshotInfo(SnapshotSummary):
    repository_id: UUID
    coverage: dict | None
    summary: dict | None
    tree: list[str]


class RepositoryInfo(BaseModel):
    id: UUID
    created_at: datetime
    owner: str
    name: str
    active_snapshot: SnapshotSummary | None
    coverage: dict | None
    summary: dict | None


class Submission(StrictBody):
    url: str = Field(max_length=256)


class Accepted(BaseModel):
    repository_id: UUID
    snapshot_id: UUID
    job_id: UUID
    status: str


class RepositoryPage(BaseModel):
    items: list[RepositoryInfo]
    next_cursor: UUID | None


class SnapshotPage(BaseModel):
    items: list[SnapshotSummary]
    next_cursor: UUID | None


class ErrorInfo(BaseModel):
    code: str
    message: str
    retryable: bool
    request_id: UUID
    details: dict = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorInfo


class Progress(StrictBody):
    completed: int = Field(ge=0)
    total: int | None = Field(ge=0)
    unit: str


class JobResult(BaseModel):
    type: str
    id: UUID


class JobInfo(BaseModel):
    id: UUID
    created_at: datetime
    snapshot_id: UUID | None
    type: str
    status: str
    stage: str | None
    progress: Progress | None
    result: JobResult | None
    error: ErrorInfo | None


class ReviewReceipt(BaseModel):
    review_id: UUID
    job_id: UUID


class ReviewInfo(BaseModel):
    id: UUID
    job_id: UUID
    repository_id: UUID
    snapshot_id: UUID
    commit_sha: str
    status: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    findings_count: int
    coverage: dict
    summary: dict
    execution: dict
    warnings: list[str]


class ReviewPage(BaseModel):
    items: list[ReviewInfo]
    next_cursor: UUID | None


class FindingInfo(BaseModel):
    id: UUID
    review_id: UUID
    snapshot_id: UUID
    commit_sha: str
    source_file_id: UUID
    created_at: datetime
    priority: int
    category: str
    agent: str | None
    title: str
    explanation: str
    impact: str | None
    recommendation: str
    severity: str
    confidence: str
    verification_status: str
    file_path: str
    start_line: int
    end_line: int
    evidence: str
    static_rule_ids: list[str]
    provenance: list[dict]


class FindingPage(BaseModel):
    items: list[FindingInfo]
    next_cursor: UUID | None
