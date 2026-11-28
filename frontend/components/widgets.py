"""Reusable UI widgets. All user/log-derived text is HTML-escaped before rendering."""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any

import streamlit as st

from components.theme import SEVERITY_COLORS, STATUS_COLORS

AGENTS: list[tuple[str, str]] = [
    ("log_reader", "Log Reader / Classifier"),
    ("remediation", "Remediation"),
    ("cookbook", "Cookbook Synthesizer"),
    ("jira", "JIRA Ticket"),
    ("notification", "Notification"),
]


def badge(text: str | None, color: str) -> str:
    label = html.escape(text or "-")
    return f'<span class="ops-badge" style="color:{color}">{label}</span>'


def severity_badge(severity: str | None) -> str:
    return badge(severity or "N/A", SEVERITY_COLORS.get(severity or "", "#8B8D98"))


def status_badge(status: str | None) -> str:
    label = (status or "unknown").replace("_", " ").upper()
    return badge(label, STATUS_COLORS.get(status or "", "#8B8D98"))


def card(label: str, value: str) -> str:
    return (
        f'<div class="ops-card"><div class="label">{html.escape(label)}</div>'
        f'<div class="value">{value}</div></div>'
    )


def fmt_dt(value: str | None) -> str:
    if not value:
        return "-"
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M:%S %Z").strip()
    except ValueError:
        return value


def fmt_ms(value: float | int | None) -> str:
    if value is None:
        return "-"
    return f"{value / 1000:.2f}s" if value >= 1000 else f"{int(value)}ms"


def latest_by_agent(executions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for execution in executions:
        latest[execution["agent_name"]] = execution
    return latest


def agent_pipeline(executions: list[dict[str, Any]]) -> None:
    """Visual workflow progress indicator for the five agents."""
    latest = latest_by_agent(executions)
    steps = []
    for key, name in AGENTS:
        execution = latest.get(key)
        status = execution["status"] if execution else "not_run"
        color = STATUS_COLORS.get(status, "#8B8D98")
        meta = fmt_ms(execution.get("duration_ms")) if execution else "not executed"
        steps.append(
            f'<div class="ops-step" style="--c:{color}"><div class="name">{html.escape(name)}</div>'
            f'<div class="st">{html.escape(status.replace("_", " "))}</div>'
            f'<div class="meta">{html.escape(meta)}</div></div>'
        )
    st.markdown(f'<div class="ops-pipeline">{"".join(steps)}</div>', unsafe_allow_html=True)


def demo_banner(health: dict[str, Any]) -> None:
    if health.get("demo_mode"):
        st.markdown(
            '<div class="ops-demo-banner">DEMO MODE: integrations are simulated, '
            "no real Slack/JIRA calls are made.</div>",
            unsafe_allow_html=True,
        )
