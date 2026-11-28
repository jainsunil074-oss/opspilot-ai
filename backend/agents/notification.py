"""Agent 5 - Notification. Posts a Slack Block Kit incident summary (deduplicated)."""

from __future__ import annotations

from typing import Any

from backend.agents.base import AgentError
from backend.schemas.agents import NotificationInput, NotificationOutput
from backend.schemas.common import AgentName, Severity
from backend.tools.slack_client import SlackClient, SlackError

EMOJI = {
    Severity.CRITICAL: ":red_circle:",
    Severity.HIGH: ":large_orange_circle:",
    Severity.MEDIUM: ":large_yellow_circle:",
    Severity.LOW: ":large_green_circle:",
}


def _mrkdwn_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_blocks(data: NotificationInput) -> tuple[str, list[dict[str, Any]]]:
    brief = data.brief
    service = ", ".join(brief.services[:3]) or "unknown"
    text = f"{brief.severity.value} incident: {brief.primary_category.value} in {service}"
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"{brief.severity.value}: {brief.title}"[:150]},
        },
        {
            "type": "section",
            "fields": [
                {
                    "type": "mrkdwn",
                    "text": f"*Severity*\n{EMOJI[brief.severity]} {brief.severity.value}",
                },
                {"type": "mrkdwn", "text": f"*Affected service*\n{_mrkdwn_escape(service)}"},
                {"type": "mrkdwn", "text": f"*Category*\n{brief.primary_category.value}"},
                {
                    "type": "mrkdwn",
                    "text": "*JIRA*\n"
                    + (
                        f"<{data.jira_issue_url}|{data.jira_issue_key}>"
                        if data.jira_issue_url
                        else "not created"
                    ),
                },
            ],
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Error summary*\n{_mrkdwn_escape(brief.summary[:900])}",
            },
        },
    ]
    if brief.root_cause:
        confidence = (
            f" _(confidence {brief.root_cause_confidence:.0%})_"
            if brief.root_cause_confidence
            else ""
        )
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Probable root cause*\n{_mrkdwn_escape(brief.root_cause[:900])}{confidence}",
                },
            }
        )
    if brief.recommendations:
        items = "\n".join(f"• {_mrkdwn_escape(r[:200])}" for r in brief.recommendations[:3])
        blocks.append(
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Suggested next steps*\n{items}"},
            }
        )
    buttons = []
    if brief.incident_url:
        buttons.append(
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "Open in OpsPilot"},
                "url": brief.incident_url,
            }
        )
    if data.jira_issue_url:
        buttons.append(
            {
                "type": "button",
                "text": {"type": "plain_text", "text": f"Open {data.jira_issue_key}"},
                "url": data.jira_issue_url,
            }
        )
    if buttons:
        blocks.append({"type": "actions", "elements": buttons})
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"OpsPilot AI · incident `{brief.incident_id[:8]}` · actions require human approval",
                }
            ],
        }
    )
    return text, blocks


class NotificationAgent:
    name = AgentName.NOTIFICATION

    def __init__(self, client: SlackClient, *, channel_id: str) -> None:
        self.client = client
        self.channel_id = channel_id

    def run(self, data: NotificationInput) -> NotificationOutput:
        if data.already_sent_ts:
            return NotificationOutput(
                sent=False,
                deduplicated=True,
                channel_id=self.channel_id,
                message_ts=data.already_sent_ts,
                skipped_reason="A notification for this failure signature was already sent recently",
                demo=self.client.is_demo,
            )
        text, blocks = build_blocks(data)
        try:
            result, attempts = self.client.post_message(self.channel_id, text, blocks)
        except SlackError as exc:
            raise AgentError(str(exc), retryable=exc.retryable) from exc
        return NotificationOutput(
            sent=True,
            channel_id=result.get("channel", self.channel_id),
            message_ts=result.get("ts"),
            demo=self.client.is_demo,
            attempts=attempts,
            payload={"text": text, "blocks": len(blocks)},
        )

    def summarize_input(self, data: NotificationInput) -> dict[str, object]:
        return {
            "channel": self.channel_id,
            "severity": data.brief.severity.value,
            "jira": data.jira_issue_key,
            "demo": self.client.is_demo,
        }

    def summarize_output(self, result: NotificationOutput) -> dict[str, object]:
        return result.model_dump(
            include={"sent", "channel_id", "message_ts", "deduplicated", "demo"}
        )
