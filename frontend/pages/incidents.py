from __future__ import annotations

import html
import json
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from components.session import AGENTS_PAGE, call, client, has_role, open_incident
from components.theme import SEVERITY_COLORS
from components.widgets import agent_pipeline, card, fmt_dt, fmt_ms, severity_badge, status_badge
from services.api_client import ApiError

ACTIVE = {"pending", "running"}
LEVEL_COLORS = {
    "FATAL": "#B4232A",
    "ERROR": "#E5484D",
    "WARN": "#E2A336",
    "INFO": "#3E63DD",
    "DEBUG": "#8B8D98",
    "UNKNOWN": "#C1C2C9",
}

st.title("Incident Analysis")


def pick_incident() -> str | None:
    recent = call(lambda: client().incidents(page_size=50)) or {"items": []}
    items = recent["items"]
    linked = st.query_params.get("id")  # deep links from JIRA tickets / Slack messages
    if linked and st.session_state.get("_linked_id") != linked:
        st.session_state["_linked_id"] = linked
        st.session_state["current_incident"] = linked
    current = st.session_state.get("current_incident")
    if not items and not current:
        st.info("No incidents yet. Start one from the **Log Upload** page.")
        return None
    options = {i["id"]: i for i in items}
    if current and current not in options:
        options = {
            current: {"id": current, "title": "(selected incident)", "severity": None},
            **options,
        }
    ids = list(options)
    chosen = st.selectbox(
        "Incident",
        ids,
        index=ids.index(current) if current in ids else 0,
        format_func=lambda i: f"{options[i].get('severity') or '...':>8} · {options[i]['title']} · {i[:8]}",
    )
    st.session_state["current_incident"] = chosen
    return chosen


def follow_progress(incident_id: str) -> None:
    """Consume the SSE stream and show live agent progress until the analysis finishes."""
    with st.status("Analysis in progress...", expanded=True) as status:
        placeholder = st.empty()
        try:
            for event, data in client().stream(incident_id):
                with placeholder.container():
                    agent_pipeline(data.get("agents", []))
                    st.caption(f"Status: {data.get('status')}")
                if event == "awaiting_approval":
                    status.update(label="Waiting for human approval", state="complete")
                if event == "complete":
                    ok = data.get("status") != "failed"
                    status.update(
                        label="Analysis finished" if ok else "Analysis failed",
                        state="complete" if ok else "error",
                    )
        except ApiError as exc:
            status.update(label=f"Progress stream unavailable: {exc}", state="error")
    st.rerun()


def render_issue(issue: dict[str, Any], index: int) -> None:
    color = SEVERITY_COLORS.get(issue["severity"], "#8B8D98")
    label = (
        f"{issue['severity']} · {issue['category']} · {issue.get('service') or 'unknown service'} "
        f"· {issue['count']}x{' · recurring' if issue['is_recurring'] else ''}"
    )
    with st.expander(label, expanded=index == 0):
        cols = st.columns(4)
        cols[0].markdown(
            card("Severity", f'<span style="color:{color}">{issue["severity"]}</span>'),
            unsafe_allow_html=True,
        )
        cols[1].markdown(card("Level", html.escape(issue["level"])), unsafe_allow_html=True)
        cols[2].markdown(
            card("Error code", html.escape(issue.get("error_code") or "-")), unsafe_allow_html=True
        )
        cols[3].markdown(
            card("Classified by", html.escape(issue["classification_source"])),
            unsafe_allow_html=True,
        )
        st.markdown(f"**Rationale:** {issue.get('rationale') or '-'}")
        st.markdown(
            f"**First / last seen:** {fmt_dt(issue.get('first_seen'))} → {fmt_dt(issue.get('last_seen'))}"
        )
        st.markdown("**Supporting log evidence**")
        for sample in issue["sample_messages"]:
            st.code(sample, language="log")
        refs = issue.get("line_numbers") or []
        if refs:
            st.caption(
                "Lines: "
                + ", ".join(str(n) for n in refs[:30])
                + (" ..." if len(refs) > 30 else "")
            )
        if issue.get("trace_ids"):
            st.caption("Trace IDs: " + ", ".join(f"`{t}`" for t in issue["trace_ids"][:10]))


def not_run(agent: str, reason: str | None = None) -> None:
    st.info(f"The {agent} has not run for this incident" + (f": {reason}" if reason else " yet."))


def agent_reason(agent_name: str) -> str | None:
    for execution in reversed(detail["agents"]):
        if execution["agent_name"] == agent_name:
            return execution["output_summary"].get("reason") or execution.get("error")
    return None


def confidence_bar(value: float | None) -> None:
    if value is not None:
        st.progress(min(max(value, 0.0), 1.0), text=f"Confidence {value:.0%}")


def render_sources(sources: list[dict[str, Any]]) -> None:
    if sources:
        st.caption(
            "Sources: "
            + "; ".join(
                f"{html.escape(s['title'])} ({s.get('doc_type') or 'doc'}, sim {s['similarity']:.2f})"
                for s in sources
            )
        )


def render_remediation(rem: dict[str, Any]) -> None:
    rc = rem["root_cause"]
    method = "LLM (grounded)" if rem.get("method") == "llm" else "rule-based playbook"
    st.markdown(
        f"#### Probable root cause  \n<small>method: {method}</small>", unsafe_allow_html=True
    )
    st.write(rc["summary"])
    confidence_bar(rc.get("confidence"))
    left, right = st.columns(2)
    with left:
        st.markdown("**Confirmed facts** (taken directly from the logs)")
        for fact in rc.get("confirmed_facts", []):
            st.markdown(f"- {fact}")
    with right:
        st.markdown("**Hypotheses** (to verify)")
        for hypothesis in rc.get("hypotheses", []):
            st.markdown(f"- {hypothesis}")
    if rc.get("evidence"):
        st.markdown("**Supporting log evidence**")
        for ev in rc["evidence"]:
            prefix = f"line {ev['line_number']}: " if ev.get("line_number") else ""
            st.code(prefix + ev["excerpt"], language="log")
    if rem.get("related_incidents"):
        st.markdown("**Related historical incidents**")
        for ref in rem["related_incidents"]:
            st.markdown(f"- {html.escape(ref['title'])} · similarity {ref['similarity']:.2f}")
    st.markdown("#### Recommendations")
    risk_icon = {"low": "🟢", "medium": "🟠", "high": "🔴"}
    for idx, rec in enumerate(rem.get("recommendations", []), start=1):
        tag = "hypothesis" if rec["is_hypothesis"] else "confirmed"
        with st.expander(
            f"{idx}. {rec['title']} · {risk_icon.get(rec['risk_level'], '')} "
            f"{rec['risk_level']} risk · {tag}",
            expanded=idx == 1,
        ):
            st.write(rec["description"])
            st.caption(f"Why: {rec['rationale']}")
            confidence_bar(rec.get("confidence"))
            render_sources(rec.get("sources", []))
    for warning in rem.get("warnings", []):
        st.caption(f"⚠ {warning}")


def render_cookbook(cb: dict[str, Any]) -> None:
    head, dl = st.columns([4, 1])
    head.markdown(f"#### {html.escape(cb['title'])}")
    dl.download_button(
        "Download .md",
        cb["markdown"],
        file_name=f"runbook-{incident_id[:8]}.md",
        mime="text/markdown",
        use_container_width=True,
    )
    st.caption(
        "OpsPilot never executes these commands. ⚠️ steps change production and need approval."
    )
    st.markdown("**Prerequisites**")
    for idx, item in enumerate(cb.get("prerequisites", [])):
        st.checkbox(item, key=f"pre-{incident_id}-{idx}")
    st.markdown("**Steps**")
    for step in cb.get("steps", []):
        flag = " ⚠️" if step["is_dangerous"] else ""
        with st.container(border=True):
            st.checkbox(
                f"**{step['order']}. {step['title']}**{flag}",
                key=f"step-{incident_id}-{step['order']}",
            )
            st.write(step["instructions"])
            if step.get("command"):
                st.code(step["command"], language="bash")
            st.markdown(
                f"**Expected:** {step['expected_result']}  \n**Validate:** {step['validation']}"
            )
            if step["is_dangerous"]:
                st.warning(f"Dangerous operation: {step['danger_reason']}")
            if step.get("rollback"):
                st.markdown(f"**Rollback:** {step['rollback']}")


def render_approval_panel() -> None:
    actions = analysis.get("actions") or {}
    planned = [name.upper() for name, a in actions.items() if a.get("run")]
    with st.container(border=True):
        st.markdown(f"#### Approval required: {' + '.join(planned) or 'external actions'}")
        st.write(
            "The agents finished their analysis. Review the root cause, remediation and runbook below. "
            "Approving lets OpsPilot create the JIRA ticket and/or send the Slack notification. "
            "Nothing is executed on your infrastructure."
        )
        for name, a in actions.items():
            st.caption(f"{name}: {a.get('reason')}")
        if not has_role("engineer"):
            st.info("An engineer or admin must approve.")
            return
        comment = st.text_input("Comment (optional)", key=f"approval-comment-{incident_id}")
        approve_col, reject_col, _ = st.columns([1, 1, 3])
        if approve_col.button("Approve", type="primary", use_container_width=True) and call(
            lambda: client().approve(incident_id, comment or None)
        ):
            st.rerun()
        if reject_col.button("Reject", use_container_width=True) and call(
            lambda: client().reject(incident_id, comment or None)
        ):
            st.rerun()


def render_external(title: str, payload: dict[str, Any] | None, agent: str, agent_key: str) -> None:
    st.markdown(f"**{title}**")
    if not payload:
        not_run(agent, agent_reason(agent_key))
        return
    if payload.get("demo"):
        st.caption("DEMO MODE: simulated, nothing was sent")
    if payload.get("error"):
        st.error(payload["error"])
    elif payload.get("issue_key"):
        verb = "Linked to existing" if payload.get("deduplicated") else "Created"
        st.success(
            f"{verb} ticket [{payload['issue_key']}]({payload['issue_url']}) · priority "
            f"{payload.get('priority') or 'default'}"
        )
    elif payload.get("sent") or payload.get("message_ts"):
        verb = "Already notified (deduplicated)" if payload.get("deduplicated") else "Sent"
        st.success(
            f"{verb} to channel `{payload.get('channel_id')}` · ts {payload.get('message_ts')}"
        )
    else:
        not_run(agent, payload.get("skipped_reason"))


incident_id = pick_incident()
if not incident_id:
    st.stop()
detail = call(lambda: client().incident(incident_id))
if not detail:
    st.stop()

if detail["status"] in ACTIVE:  # live progress until done or paused for approval
    st.markdown(f"### {html.escape(detail['title'])}")
    follow_progress(incident_id)

header, actions = st.columns([5, 2])
with header:
    st.markdown(f"### {html.escape(detail['title'])}")
    st.markdown(
        f"{severity_badge(detail['severity'])} &nbsp; {status_badge(detail['status'])} &nbsp; "
        f"<code>{detail['id']}</code>",
        unsafe_allow_html=True,
    )
with actions:
    report = json.dumps(detail, indent=2, default=str)
    st.download_button(
        "Download JSON report",
        report,
        file_name=f"incident-{detail['id'][:8]}.json",
        mime="application/json",
        use_container_width=True,
    )
    can_resolve = detail["status"] == "completed" and has_role("engineer")
    if (
        can_resolve
        and st.button("Mark resolved", use_container_width=True)
        and call(lambda: client().resolve(incident_id))
    ):
        st.rerun()

if detail["status"] == "failed":
    st.error(f"Analysis failed: {detail.get('error') or 'unknown error'}")

analysis = detail.get("analysis") or {}
if detail["status"] == "awaiting_approval":
    render_approval_panel()
for approval in detail.get("approvals", []):
    if approval["status"] != "pending":
        st.caption(
            f"Approval {approval['status']} at {fmt_dt(approval['decided_at'])}"
            + (f": {approval['comment']}" if approval.get("comment") else "")
        )

stats = detail.get("parse_stats") or {}
levels = detail.get("level_counts") or {}
cols = st.columns(5)
cols[0].metric("Log entries", stats.get("parsed_entries", 0))
cols[1].metric("Errors", levels.get("ERROR", 0) + levels.get("FATAL", 0))
cols[2].metric("Warnings", levels.get("WARN", 0))
cols[3].metric("Issue groups", len(detail["issues"]))
cols[4].metric("Analysis time", fmt_ms(detail.get("duration_ms")))

agent_pipeline(detail["agents"])
if st.button("Open in Agent Monitor"):
    open_incident(incident_id, AGENTS_PAGE)

tabs = st.tabs(
    [
        "Overview",
        "Issues & evidence",
        "Root cause & remediation",
        "Cookbook",
        "JIRA & Slack",
        "Raw logs",
    ]
)

with tabs[0]:
    st.markdown("**Error summary**")
    st.write(detail.get("error_summary") or "-")
    st.markdown(
        "**Affected services:** "
        + (", ".join(f"`{s}`" for s in detail["affected_services"]) or "-")
    )
    st.markdown(f"**Primary category:** `{detail.get('primary_category') or '-'}`")
    warnings = (analysis.get("structured_logs") or {}).get("warnings") or []
    for warning in warnings:
        st.warning(warning)
    left, right = st.columns(2)
    with left:
        level_df = pd.DataFrame([{"level": k, "count": v} for k, v in levels.items() if v])
        if not level_df.empty:
            fig = px.bar(
                level_df, x="level", y="count", color="level", color_discrete_map=LEVEL_COLORS
            )
            fig.update_layout(
                height=280,
                showlegend=False,
                margin={"l": 0, "r": 0, "t": 30, "b": 0},
                title="Log level distribution",
                xaxis_title=None,
            )
            st.plotly_chart(fig, use_container_width=True)
    with right:
        issues_df = pd.DataFrame(detail["issues"])
        if not issues_df.empty:
            agg = (
                issues_df.groupby(["service", "severity"], dropna=False)["count"]
                .sum()
                .reset_index()
            )
            agg["service"] = agg["service"].fillna("unknown")
            fig = px.bar(
                agg,
                x="count",
                y="service",
                color="severity",
                orientation="h",
                color_discrete_map=SEVERITY_COLORS,
            )
            fig.update_layout(
                height=280,
                margin={"l": 0, "r": 0, "t": 30, "b": 0},
                title="Occurrences by service",
                legend_title_text="",
                yaxis_title=None,
            )
            st.plotly_chart(fig, use_container_width=True)
    st.caption(
        f"Files: {', '.join(f['filename'] for f in detail['files'])} · created {fmt_dt(detail['created_at'])}"
        f" · completed {fmt_dt(detail.get('completed_at'))} · tokens {detail['total_tokens']}"
    )

with tabs[1]:
    if not detail["issues"]:
        st.success("No error or warning groups were detected in these logs.")
    for idx, issue in enumerate(detail["issues"]):
        render_issue(issue, idx)

with tabs[2]:
    remediation = analysis.get("remediation")
    if not remediation:
        not_run("Remediation Agent", agent_reason("remediation"))
    else:
        render_remediation(remediation)

with tabs[3]:
    cookbook = analysis.get("cookbook")
    if not cookbook:
        not_run("Cookbook Synthesizer Agent", agent_reason("cookbook"))
    else:
        render_cookbook(cookbook)

with tabs[4]:
    left, right = st.columns(2)
    with left:
        render_external("JIRA ticket", analysis.get("jira_ticket"), "JIRA Ticket Agent", "jira")
    with right:
        render_external(
            "Slack notification",
            analysis.get("slack_notification"),
            "Notification Agent",
            "notification",
        )
    st.caption(f"Approval: {detail.get('approval_status', 'not_required')}")

with tabs[5]:
    chosen_levels = st.multiselect("Levels", list(LEVEL_COLORS), default=["FATAL", "ERROR", "WARN"])
    entries = call(lambda: client().logs(incident_id, levels=chosen_levels, limit=1000)) or []
    if entries:
        frame = pd.DataFrame(entries)[
            [
                "source_file",
                "line_number",
                "timestamp",
                "level",
                "service",
                "error_code",
                "trace_id",
                "message",
            ]
        ]
        st.dataframe(frame, hide_index=True, use_container_width=True, height=420)
    else:
        st.caption("No entries for the selected levels.")
