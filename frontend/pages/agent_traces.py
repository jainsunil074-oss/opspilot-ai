from __future__ import annotations

import time

import streamlit as st

from components.session import call, client
from components.widgets import AGENTS, agent_pipeline, fmt_dt, fmt_ms, latest_by_agent, status_badge

st.title("Agent Execution Monitor")

recent = call(lambda: client().incidents(page_size=50)) or {"items": []}
items = {i["id"]: i for i in recent["items"]}
if not items:
    st.info("No incidents yet.")
    st.stop()
ids = list(items)
current = st.session_state.get("current_incident")
incident_id = st.selectbox(
    "Incident",
    ids,
    index=ids.index(current) if current in ids else 0,
    format_func=lambda i: f"{items[i]['status']:>10} · {items[i]['title']} · {i[:8]}",
)
st.session_state["current_incident"] = incident_id

auto = st.toggle("Auto-refresh every 2s while running", value=True)
executions = call(lambda: client().agents(incident_id)) or []
agent_pipeline(executions)

latest = latest_by_agent(executions)
for key, name in AGENTS:
    execution = latest.get(key)
    with st.container(border=True):
        top = st.columns([3, 2, 2, 2, 1])
        top[0].markdown(f"**{name}**")
        top[1].markdown(
            status_badge(execution["status"] if execution else "not_run"), unsafe_allow_html=True
        )
        if not execution:
            top[2].caption("Not executed for this incident")
            continue
        top[2].caption(f"Start: {fmt_dt(execution['started_at'])}")
        top[3].caption(f"End: {fmt_dt(execution['completed_at'])}")
        top[4].caption(fmt_ms(execution["duration_ms"]))
        meta = st.columns(4)
        meta[0].caption(f"Retries: {execution['retry_count']}")
        meta[1].caption(f"Model: {execution.get('model') or 'deterministic'}")
        meta[2].caption(
            f"Tokens: {execution['prompt_tokens']} in / {execution['completion_tokens']} out"
        )
        meta[3].caption(f"Cost: ${execution['cost_usd']:.5f}")
        left, right = st.columns(2)
        with left:
            st.markdown("Input summary")
            st.json(execution["input_summary"], expanded=False)
        with right:
            st.markdown("Output summary")
            st.json(execution["output_summary"], expanded=False)
        if execution.get("error"):
            st.error(execution["error"])

if auto and items[incident_id]["status"] in ("pending", "running"):
    time.sleep(2)
    st.rerun()
