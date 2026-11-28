"""Input/output contracts for all five agents.

These are the shared contracts between the platform (Developer A) and agent engineering
(Developer B). Milestone 1 implements the Log Reader Agent; the remaining schemas are fixed
now so API, DB and UI work can proceed in parallel.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from backend.schemas.common import IssueCategory, LogLevel, Severity
from backend.schemas.logs import ClassifiedIssue, LogEntry, ParseStats


class TokenUsage(BaseModel):
    model: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            model=self.model or other.model,
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            cost_usd=round(self.cost_usd + other.cost_usd, 6),
        )


# ---------------------------------------------------------------- Agent 1: Log Reader
class LogFileInput(BaseModel):
    file_id: str
    filename: str
    file_format: Literal["txt", "log", "json", "csv"]
    content: str


class LogReaderInput(BaseModel):
    files: list[LogFileInput] = Field(min_length=1)


class LogReaderOutput(BaseModel):
    entries: list[LogEntry]
    parse_stats: ParseStats
    level_counts: dict[LogLevel, int]
    services: list[str]
    issues: list[ClassifiedIssue]
    severity: Severity
    primary_category: IssueCategory
    summary: str
    warnings: list[str] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)


# ---------------------------------------------------------------- Agent 2: Remediation
class Evidence(BaseModel):
    line_number: int | None = None
    source_file: str | None = None
    excerpt: str


class SourceReference(BaseModel):
    document_id: str
    title: str
    chunk_index: int
    similarity: float


class RootCause(BaseModel):
    summary: str
    confirmed_facts: list[str]
    hypotheses: list[str]
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[Evidence]


class RemediationRecommendation(BaseModel):
    title: str
    description: str
    rationale: str
    confidence: float = Field(ge=0.0, le=1.0)
    is_hypothesis: bool
    risk_level: Literal["low", "medium", "high"]
    evidence: list[Evidence] = Field(default_factory=list)
    sources: list[SourceReference] = Field(default_factory=list)


class RemediationOutput(BaseModel):
    root_cause: RootCause
    recommendations: list[RemediationRecommendation]
    related_incidents: list[SourceReference] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)


# ---------------------------------------------------------------- Agent 3: Cookbook
class CookbookStep(BaseModel):
    order: int
    title: str
    instructions: str
    command: str | None = None  # displayed only, never executed by the platform
    expected_result: str
    validation: str
    rollback: str | None = None
    is_dangerous: bool = False
    danger_reason: str | None = None


class CookbookOutput(BaseModel):
    title: str
    prerequisites: list[str]
    steps: list[CookbookStep]
    markdown: str
    usage: TokenUsage = Field(default_factory=TokenUsage)


# ---------------------------------------------------------------- Agent 4: JIRA
class JiraTicketOutput(BaseModel):
    created: bool
    issue_key: str | None = None
    issue_url: str | None = None
    priority: str | None = None
    deduplicated: bool = False
    skipped_reason: str | None = None
    demo: bool = False


# ---------------------------------------------------------------- Agent 5: Notification
class NotificationOutput(BaseModel):
    sent: bool
    channel_id: str | None = None
    message_ts: str | None = None
    deduplicated: bool = False
    skipped_reason: str | None = None
    demo: bool = False
