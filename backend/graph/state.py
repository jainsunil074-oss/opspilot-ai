"""Shared LangGraph state contract (IncidentState).

Milestone 1 runs the Log Reader Agent through a sequential runner that fills this same state
shape. Milestone 2 wires it into a LangGraph StateGraph with Postgres checkpointing; nodes
return partial updates and list fields are merged with `operator.add`.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class AgentHistoryItem(TypedDict, total=False):
    agent: str
    status: str
    started_at: str
    completed_at: str
    duration_ms: int
    retry_count: int
    error: str | None


class IncidentState(TypedDict, total=False):
    incident_id: str
    tenant_id: str
    uploaded_file_id: list[str]
    raw_logs: list[dict[str, Any]]  # [{file_id, filename, file_format, content}]
    structured_logs: dict[str, Any]  # LogReaderOutput minus entries (entries persisted to DB)
    classified_issues: list[dict[str, Any]]
    severity: str
    root_cause: dict[str, Any] | None
    remediation_recommendations: list[dict[str, Any]]
    cookbook: dict[str, Any] | None
    jira_ticket: dict[str, Any] | None
    slack_notification: dict[str, Any] | None
    approval_status: str
    execution_status: str
    agent_execution_history: Annotated[list[AgentHistoryItem], operator.add]
    errors: Annotated[list[str], operator.add]
