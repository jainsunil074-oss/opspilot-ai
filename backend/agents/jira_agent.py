"""Agent 4 - JIRA Ticket. Builds an ADF ticket from the incident brief and creates it (deduplicated)."""

from __future__ import annotations

from typing import Any

from backend.agents.base import AgentError
from backend.schemas.agents import IncidentBrief, JiraTicketInput, JiraTicketOutput
from backend.schemas.common import AgentName, Severity
from backend.tools.jira_client import JiraClient, JiraError

PRIORITY = {
    Severity.CRITICAL: "Highest",
    Severity.HIGH: "High",
    Severity.MEDIUM: "Medium",
    Severity.LOW: "Low",
}


def _text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value[:30000]}


def _para(value: str) -> dict[str, Any]:
    return {"type": "paragraph", "content": [_text(value)]} if value else {"type": "paragraph"}


def _heading(value: str) -> dict[str, Any]:
    return {"type": "heading", "attrs": {"level": 3}, "content": [_text(value)]}


def _bullets(items: list[str]) -> dict[str, Any]:
    return {
        "type": "bulletList",
        "content": [{"type": "listItem", "content": [_para(item)]} for item in items],
    }


def build_description(brief: IncidentBrief) -> dict[str, Any]:
    """Atlassian Document Format body for the ticket."""
    content: list[dict[str, Any]] = [
        _para(f"Created by OpsPilot AI for incident {brief.incident_id}."),
        _heading("Summary"),
        _para(brief.summary),
        _heading("Details"),
        _bullets(
            [
                f"Severity: {brief.severity.value}",
                f"Category: {brief.primary_category.value}",
                f"Affected services: {', '.join(brief.services) or 'unknown'}",
            ]
        ),
        _heading("Probable root cause"),
        _para(
            (brief.root_cause or "Not determined yet.")
            + (
                f" (confidence {brief.root_cause_confidence:.0%})"
                if brief.root_cause_confidence
                else ""
            )
        ),
    ]
    if brief.recommendations:
        content += [_heading("Recommended actions"), _bullets(brief.recommendations[:8])]
    if brief.evidence:
        refs = "\n".join(
            (f"line {e.line_number}: " if e.line_number else "") + e.excerpt[:300]
            for e in brief.evidence[:8]
        )
        content += [
            _heading("Log references"),
            {"type": "codeBlock", "attrs": {"language": "text"}, "content": [_text(refs)]},
        ]
    if brief.incident_url:
        content += [
            {
                "type": "paragraph",
                "content": [
                    {
                        "type": "text",
                        "text": "Open in OpsPilot",
                        "marks": [{"type": "link", "attrs": {"href": brief.incident_url}}],
                    }
                ],
            }
        ]
    return {"type": "doc", "version": 1, "content": content}


def build_summary(brief: IncidentBrief) -> str:
    service = brief.services[0] if brief.services else "unknown service"
    return f"[{brief.severity.value}] {brief.primary_category.value} in {service}: {brief.title}"[
        :250
    ]


class JiraTicketAgent:
    name = AgentName.JIRA

    def __init__(self, client: JiraClient, *, project_key: str, issue_type: str = "Task") -> None:
        self.client = client
        self.project_key = project_key
        self.issue_type = issue_type

    def build_fields(self, brief: IncidentBrief, *, with_priority: bool = True) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "project": {"key": self.project_key},
            "issuetype": {"name": self.issue_type},
            "summary": build_summary(brief),
            "description": build_description(brief),
            "labels": [
                "opspilot",
                f"sev-{brief.severity.value.lower()}",
                brief.primary_category.value,
            ],
        }
        if with_priority:
            fields["priority"] = {"name": PRIORITY[brief.severity]}
        return fields

    def run(self, data: JiraTicketInput) -> JiraTicketOutput:
        if data.existing_issue_key:
            return JiraTicketOutput(
                created=False,
                deduplicated=True,
                issue_key=data.existing_issue_key,
                issue_url=data.existing_issue_url,
                skipped_reason="An open ticket already exists for this failure signature",
                demo=self.client.is_demo,
            )
        fields = self.build_fields(data.brief)
        attempts = 0
        try:
            try:
                issue, attempts = self.client.create_issue(fields)
            except JiraError as exc:
                # Many projects don't expose "priority" on the create screen: retry without it.
                if exc.status == 400 and "priority" in exc.errors:
                    fields = self.build_fields(data.brief, with_priority=False)
                    issue, more = self.client.create_issue(fields)
                    attempts += more + 1
                else:
                    raise
        except JiraError as exc:
            raise AgentError(str(exc), retryable=exc.retryable) from exc
        return JiraTicketOutput(
            created=True,
            issue_key=issue["key"],
            issue_url=issue["url"],
            priority=fields.get("priority", {}).get("name"),
            summary=fields["summary"],
            demo=self.client.is_demo,
            attempts=attempts,
            request_payload={k: v for k, v in fields.items() if k != "description"},
        )

    def summarize_input(self, data: JiraTicketInput) -> dict[str, object]:
        return {
            "project": self.project_key,
            "severity": data.brief.severity.value,
            "dedup_key": data.dedup_key[:16],
            "existing": data.existing_issue_key,
            "demo": self.client.is_demo,
        }

    def summarize_output(self, result: JiraTicketOutput) -> dict[str, object]:
        return result.model_dump(
            include={"created", "issue_key", "issue_url", "priority", "deduplicated", "demo"}
        )
