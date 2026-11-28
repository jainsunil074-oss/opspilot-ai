from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from components.session import call, client, open_incident
from components.theme import SEVERITY_COLORS, SEVERITY_ORDER
from components.widgets import AGENTS, fmt_ms

st.title("Dashboard")

days = st.segmented_control(
    "Window", options=[7, 30, 90], default=30, format_func=lambda d: f"{d} days"
)
stats = call(lambda: client().dashboard(days=days or 30))
if not stats:
    st.stop()

sev = stats["by_severity"]

# Incidents paused at the human-in-the-loop gate are the most urgent thing to act on.
pending = call(lambda: client().incidents(status=["awaiting_approval"], page_size=10)) or {
    "items": []
}
for item in pending["items"]:
    with st.container(border=True):
        text_col, button_col = st.columns([4, 1])
        text_col.markdown(
            f"**Approval needed** · {item['severity']} · {item['title']}  \n"
            "Review the analysis, then approve or reject the JIRA ticket / Slack notification."
        )
        if button_col.button(
            "Review", key=f"review-{item['id']}", type="primary", use_container_width=True
        ):
            open_incident(item["id"])


def metric_grid(items: list[tuple[str, object]], per_row: int = 3) -> None:
    """Wrap metric cards so labels and values stay readable on narrow windows."""
    for start in range(0, len(items), per_row):
        cols = st.columns(per_row)
        for col, (label, value) in zip(cols, items[start : start + per_row], strict=False):
            col.metric(label, value)


metric_grid(
    [
        ("Total incidents", stats["total_incidents"]),
        ("Critical", sev.get("CRITICAL", 0)),
        ("High", sev.get("HIGH", 0)),
        ("Medium", sev.get("MEDIUM", 0)),
        ("Resolved", stats["resolved"]),
        ("Active investigations", stats["active_investigations"]),
    ]
)
metric_grid(
    [
        ("Avg analysis time", fmt_ms(stats["avg_analysis_duration_ms"])),
        ("Failed analyses", stats["failed"]),
        ("LLM tokens", f"{stats['total_tokens']:,}"),
        ("LLM cost", f"${stats['total_cost_usd']:.4f}"),
    ],
    per_row=4,
)

if stats["total_incidents"] == 0:
    st.info(
        "No incidents yet. Upload logs on the **Log Upload** page to start your first analysis."
    )
    st.stop()

left, right = st.columns([3, 2])
with left:
    st.subheader("Incident trend")
    trend = pd.DataFrame(stats["trends"])
    if trend.empty:
        st.caption(f"No incidents in the last {days} days.")
    else:
        fig = px.bar(
            trend,
            x="date",
            y="count",
            color="severity",
            category_orders={"severity": SEVERITY_ORDER},
            color_discrete_map=SEVERITY_COLORS,
        )
        fig.update_layout(
            barmode="stack",
            height=320,
            margin={"l": 0, "r": 0, "t": 10, "b": 0},
            legend_title_text="",
            xaxis_title=None,
            yaxis_title="Incidents",
        )
        st.plotly_chart(fig, use_container_width=True)
with right:
    st.subheader("Severity mix")
    mix = pd.DataFrame([{"severity": s, "count": sev.get(s, 0)} for s in SEVERITY_ORDER])
    mix = mix[mix["count"] > 0]
    fig = px.pie(
        mix,
        names="severity",
        values="count",
        hole=0.55,
        color="severity",
        color_discrete_map=SEVERITY_COLORS,
    )
    fig.update_layout(height=320, margin={"l": 0, "r": 0, "t": 10, "b": 0}, legend_title_text="")
    st.plotly_chart(fig, use_container_width=True)

left, right = st.columns(2)
with left:
    st.subheader("Most affected services")
    services = pd.DataFrame(stats["top_services"])
    if services.empty:
        st.caption("No service data yet.")
    else:
        fig = px.bar(services.sort_values("count"), x="count", y="service", orientation="h")
        fig.update_layout(
            height=320,
            margin={"l": 0, "r": 0, "t": 10, "b": 0},
            xaxis_title="Incidents",
            yaxis_title=None,
        )
        st.plotly_chart(fig, use_container_width=True)
with right:
    st.subheader("Agent execution statistics")
    names = dict(AGENTS)
    agent_df = pd.DataFrame(
        [
            {
                "Agent": names[a["agent_name"]],
                "Runs": a["runs"],
                "Succeeded": a["succeeded"],
                "Failed": a["failed"],
                "Avg duration": fmt_ms(a["avg_duration_ms"]),
            }
            for a in stats["agent_stats"]
        ]
    )
    st.dataframe(agent_df, hide_index=True, use_container_width=True)
    melted = agent_df.melt(
        id_vars="Agent", value_vars=["Succeeded", "Failed"], var_name="Outcome", value_name="Count"
    )
    fig = px.bar(
        melted,
        x="Agent",
        y="Count",
        color="Outcome",
        color_discrete_map={"Succeeded": "#30A46C", "Failed": "#E5484D"},
    )
    fig.update_layout(
        height=220, margin={"l": 0, "r": 0, "t": 10, "b": 0}, legend_title_text="", xaxis_title=None
    )
    st.plotly_chart(fig, use_container_width=True)
