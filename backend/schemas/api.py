"""REST request/response models. Field names here are the public API contract."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from backend.schemas.common import (
    AgentName,
    AgentStatus,
    IncidentStatus,
    IssueCategory,
    LogLevel,
    Role,
    Severity,
)

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


def _validate_email(value: str) -> str:
    # Syntactic check only: internal domains such as *.local are legitimate for operator accounts.
    value = value.strip().lower()
    if not _EMAIL_RE.fullmatch(value):
        raise ValueError("Invalid email address")
    return value


Email = Annotated[str, Field(min_length=3, max_length=320), AfterValidator(_validate_email)]


class _ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- auth
class LoginRequest(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=72)


class UserOut(_ORM):
    id: UUID
    email: str
    full_name: str | None
    role: Role
    tenant_id: UUID
    is_active: bool


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int
    user: UserOut


class UserCreate(BaseModel):
    email: Email
    full_name: str | None = Field(default=None, max_length=200)
    password: str = Field(min_length=10, max_length=72)
    role: Role = Role.VIEWER


# ---------------------------------------------------------------- files
class UploadedFileOut(_ORM):
    id: UUID
    filename: str
    file_format: str
    size_bytes: int
    line_count: int
    sha256: str
    redaction_count: int
    created_at: datetime


# ---------------------------------------------------------------- incidents
class AnalyzeRequest(BaseModel):
    file_ids: list[UUID] = Field(min_length=1, max_length=10)
    title: str | None = Field(default=None, max_length=200)


class AnalyzeResponse(BaseModel):
    incident_id: UUID
    status: IncidentStatus
    stream_url: str


class IncidentSummary(_ORM):
    id: UUID
    title: str
    status: IncidentStatus
    severity: Severity | None
    primary_category: IssueCategory | None
    affected_services: list[str]
    error_summary: str | None
    created_at: datetime
    completed_at: datetime | None
    duration_ms: int | None


class ClassifiedIssueOut(_ORM):
    id: UUID
    signature: str
    category: IssueCategory
    severity: Severity
    level: LogLevel
    service: str | None
    error_code: str | None
    count: int
    first_seen: datetime | None
    last_seen: datetime | None
    is_recurring: bool
    sample_messages: list[str]
    trace_ids: list[str]
    line_numbers: list[int]
    classification_source: str
    rationale: str | None


class AgentExecutionOut(_ORM):
    id: UUID
    agent_name: AgentName
    status: AgentStatus
    started_at: datetime | None
    completed_at: datetime | None
    duration_ms: int | None
    retry_count: int
    input_summary: dict[str, Any]
    output_summary: dict[str, Any]
    error: str | None
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float


class IncidentFileRef(BaseModel):
    id: UUID
    filename: str
    file_format: str


class IncidentDetail(IncidentSummary):
    level_counts: dict[str, int]
    parse_stats: dict[str, Any]
    analysis: dict[str, Any]
    error: str | None
    total_tokens: int
    total_cost_usd: float
    files: list[IncidentFileRef]
    issues: list[ClassifiedIssueOut]
    agents: list[AgentExecutionOut]
    approval_status: str = "not_required"
    approvals: list[ApprovalOut] = Field(default_factory=list)


class LogEntryOut(_ORM):
    id: UUID
    line_number: int
    timestamp: datetime | None
    level: LogLevel
    service: str | None
    message: str
    error_code: str | None
    trace_id: str | None
    source_file: str | None = None


class IncidentPage(BaseModel):
    items: list[IncidentSummary]
    total: int
    page: int
    page_size: int


# ---------------------------------------------------------------- dashboard
class TrendPoint(BaseModel):
    date: str
    severity: str
    count: int


class ServiceCount(BaseModel):
    service: str
    count: int


class AgentStat(BaseModel):
    agent_name: AgentName
    runs: int
    succeeded: int
    failed: int
    avg_duration_ms: float | None


class DashboardStats(BaseModel):
    total_incidents: int
    by_severity: dict[str, int]
    resolved: int
    active_investigations: int
    failed: int
    avg_analysis_duration_ms: float | None
    trends: list[TrendPoint]
    top_services: list[ServiceCount]
    agent_stats: list[AgentStat]
    total_tokens: int
    total_cost_usd: float


class HealthOut(BaseModel):
    status: str
    version: str
    environment: str
    checks: dict[str, str]
    llm_enabled: bool
    demo_mode: bool


# ---------------------------------------------------------------- approvals
class DecisionRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)


class ApprovalOut(_ORM):
    id: UUID
    action_type: str
    status: str
    requested_at: datetime
    decided_by: UUID | None
    decided_at: datetime | None
    comment: str | None


# ---------------------------------------------------------------- knowledge base
DocType = Literal[
    "runbook", "incident_report", "troubleshooting", "technical_doc", "remediation_report"
]


class KnowledgeDocOut(_ORM):
    id: UUID
    title: str
    doc_type: str
    filename: str | None
    status: str
    chunk_count: int
    doc_metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class KnowledgeHit(BaseModel):
    document_id: str
    title: str
    doc_type: str
    chunk_index: int
    content: str
    similarity: float
    suspicious: bool


# ---------------------------------------------------------------- integrations
class SlackSettingsIn(BaseModel):
    enabled: bool = True
    bot_token: str | None = Field(
        default=None, max_length=300, description="Leave blank to keep the stored token"
    )
    channel_id: str = Field(pattern=r"^[CGD][A-Z0-9]{6,20}$")
    notify_min_severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"] = "HIGH"


class JiraSettingsIn(BaseModel):
    enabled: bool = True
    base_url: str = Field(max_length=300)
    email: Email
    api_token: str | None = Field(
        default=None, max_length=500, description="Leave blank to keep the stored token"
    )
    project_key: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,19}$")
    issue_type: str = Field(default="Task", min_length=1, max_length=60)
    create_for_high: bool = True


class IntegrationOut(BaseModel):
    provider: str
    enabled: bool
    configured: bool
    source: str
    demo: bool
    config: dict[str, Any]
    secrets: dict[str, str | None]  # masked, never the real value


class IntegrationTestOut(BaseModel):
    provider: str
    ok: bool
    detail: dict[str, Any] | str


IncidentDetail.model_rebuild()
