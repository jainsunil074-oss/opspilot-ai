"""Log parsing and classification data contracts (Log Reader Agent domain)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.schemas.common import IssueCategory, LogLevel, Severity

LogFormat = Literal["txt", "log", "json", "csv"]


class LogEntry(BaseModel):
    line_number: int
    timestamp: datetime | None = None
    level: LogLevel = LogLevel.UNKNOWN
    service: str | None = None
    message: str
    error_code: str | None = None
    trace_id: str | None = None
    raw: str
    source_file: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class ParseStats(BaseModel):
    total_lines: int = 0
    parsed_entries: int = 0
    multiline_merged: int = 0
    skipped_lines: int = 0
    truncated: bool = False
    detected_format: str = "text"


class IssueGroup(BaseModel):
    """A set of log entries collapsed by (service, level, normalized message signature)."""

    signature: str
    service: str | None
    level: LogLevel
    error_code: str | None = None
    error_codes: list[str] = Field(default_factory=list)  # every distinct code / HTTP status seen
    count: int
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    sample_messages: list[str] = Field(default_factory=list)
    line_numbers: list[int] = Field(default_factory=list)
    trace_ids: list[str] = Field(default_factory=list)


class ClassifiedIssue(IssueGroup):
    category: IssueCategory
    severity: Severity
    is_recurring: bool
    related_count: int = 0  # occurrences across all groups with the same service + category
    classification_source: Literal["rule", "llm"] = "rule"
    rationale: str
