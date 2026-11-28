from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pandas as pd
import streamlit as st

from components.session import call, client, open_incident
from components.theme import SEVERITY_ORDER

st.title("Incident History")

services = call(lambda: client().services()) or []
with st.container(border=True):
    c1, c2, c3 = st.columns([3, 2, 2])
    query = c1.text_input("Search title / summary", max_chars=200)
    severities = c2.multiselect("Severity", SEVERITY_ORDER)
    service = c3.selectbox("Service", ["(any)", *services])
    c4, c5, c6 = st.columns([3, 2, 2])
    today = date.today()
    window = c4.date_input("Date range", value=(today - timedelta(days=30), today), max_value=today)
    statuses = c5.multiselect("Status", ["pending", "running", "completed", "failed", "resolved"])
    page_size = c6.selectbox("Rows", [20, 50, 100], index=0)

date_from = date_to = None
if isinstance(window, tuple) and len(window) == 2:
    date_from = datetime.combine(window[0], time.min, tzinfo=UTC).isoformat()
    date_to = datetime.combine(window[1], time.max, tzinfo=UTC).isoformat()

page = st.session_state.get("history_page", 1)
result = call(
    lambda: client().incidents(
        q=query or None,
        severity=severities,
        status=statuses,
        service=None if service == "(any)" else service,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
)
if not result:
    st.stop()

st.caption(f"{result['total']} incident(s) match")
if not result["items"]:
    st.stop()

frame = pd.DataFrame(result["items"])
frame["services"] = frame["affected_services"].apply(lambda s: ", ".join(s[:4]))
view = frame[
    [
        "created_at",
        "severity",
        "status",
        "title",
        "primary_category",
        "services",
        "duration_ms",
        "id",
    ]
]
selection = st.dataframe(
    view,
    hide_index=True,
    use_container_width=True,
    on_select="rerun",
    selection_mode="single-row",
    column_config={
        "created_at": st.column_config.DatetimeColumn("Created", format="YYYY-MM-DD HH:mm"),
        "duration_ms": st.column_config.NumberColumn("Duration (ms)"),
        "id": st.column_config.TextColumn("Incident ID"),
    },
)
rows = selection.selection.rows if selection else []
if rows:
    chosen = view.iloc[rows[0]]
    st.markdown(f"Selected: **{chosen['title']}**")
    if st.button("Open incident analysis", type="primary"):
        open_incident(chosen["id"])

pages = max(1, -(-result["total"] // page_size))
prev_col, info_col, next_col = st.columns([1, 2, 1])
if prev_col.button("Previous", disabled=page <= 1):
    st.session_state["history_page"] = page - 1
    st.rerun()
info_col.caption(f"Page {page} of {pages}")
if next_col.button("Next", disabled=page >= pages):
    st.session_state["history_page"] = page + 1
    st.rerun()
