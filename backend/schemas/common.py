"""Shared enums and the consistent API response envelope."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"

    @property
    def rank(self) -> int:
        return {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}[self.value]

    @classmethod
    def max(cls, *values: Severity) -> Severity:
        return max(values, key=lambda s: s.rank) if values else cls.LOW

    def bump(self, steps: int = 1) -> Severity:
        order = [Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL]
        return order[max(0, min(len(order) - 1, self.rank + steps))]


class LogLevel(StrEnum):
    FATAL = "FATAL"
    ERROR = "ERROR"
    WARN = "WARN"
    INFO = "INFO"
    DEBUG = "DEBUG"
    UNKNOWN = "UNKNOWN"


class IssueCategory(StrEnum):
    DATABASE_CONNECTION = "database_connection"
    HTTP_5XX = "http_5xx"
    MEMORY_PRESSURE = "memory_pressure"
    AUTH_FAILURE = "auth_failure"
    K8S_POD_CRASH = "k8s_pod_crash"
    NETWORK = "network"
    DISK = "disk"
    TIMEOUT = "timeout"
    APPLICATION_ERROR = "application_error"
    UNKNOWN = "unknown"


class IncidentStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    RESOLVED = "resolved"

    @property
    def is_terminal(self) -> bool:
        return self in {
            IncidentStatus.COMPLETED,
            IncidentStatus.FAILED,
            IncidentStatus.REJECTED,
            IncidentStatus.RESOLVED,
        }


class AgentName(StrEnum):
    LOG_READER = "log_reader"
    REMEDIATION = "remediation"
    COOKBOOK = "cookbook"
    JIRA = "jira"
    NOTIFICATION = "notification"


AGENT_ORDER: tuple[AgentName, ...] = tuple(AgentName)
AGENT_DISPLAY_NAMES: dict[AgentName, str] = {
    AgentName.LOG_READER: "Log Reader / Classifier",
    AgentName.REMEDIATION: "Remediation",
    AgentName.COOKBOOK: "Cookbook Synthesizer",
    AgentName.JIRA: "JIRA Ticket",
    AgentName.NOTIFICATION: "Notification",
}


class AgentStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class Role(StrEnum):
    ADMIN = "admin"
    ENGINEER = "engineer"
    VIEWER = "viewer"


class ApprovalStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ErrorInfo(BaseModel):
    code: str
    message: str
    details: Any = None


class ApiResponse[T](BaseModel):
    """Every endpoint returns this envelope: {success, data, error, meta}."""

    success: bool = True
    data: T | None = None
    error: ErrorInfo | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


def ok[T](data: T, **meta: Any) -> ApiResponse[T]:
    return ApiResponse[T](data=data, meta=meta)
