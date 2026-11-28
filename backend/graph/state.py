"""Shared LangGraph state (IncidentState).

Everything in the state is JSON-serialisable (it is checkpointed to Postgres). Raw logs and parsed
entries are NOT kept in the state - they live in the database and are referenced by incident_id.
Nodes return partial updates; `agent_execution_history` and `errors` are append-only reducers.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class AgentHistoryItem(TypedDict, total=False):
    agent: str
    status: str
    detail: str


class IncidentState(TypedDict, total=False):
    incident_id: str
    tenant_id: str
    title: str
    uploaded_file_id: list[str]
    structured_logs: dict[str, Any]  # LogReaderOutput minus entries
    classified_issues: list[dict[str, Any]]
    severity: str
    primary_category: str
    services: list[str]
    summary: str
    retrieved_context: list[dict[str, Any]]
    remediation: dict[str, Any] | None
    root_cause: dict[str, Any] | None
    remediation_recommendations: list[dict[str, Any]]
    cookbook: dict[str, Any] | None
    actions: dict[str, Any]  # {"jira": {...}, "slack": {...}}
    approval_status: str
    jira_ticket: dict[str, Any] | None
    slack_notification: dict[str, Any] | None
    execution_status: str
    agent_execution_history: Annotated[list[AgentHistoryItem], operator.add]
    errors: Annotated[list[str], operator.add]
