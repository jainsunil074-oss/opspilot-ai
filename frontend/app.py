"""OpsPilot AI - Streamlit entrypoint: authentication gate + navigation."""

from __future__ import annotations

import streamlit as st

from components.session import call, client, logout
from components.theme import inject_css
from components.widgets import demo_banner
from services.api_client import ApiClient, ApiError

st.set_page_config(page_title="OpsPilot AI", page_icon=":material/radar:", layout="wide")
inject_css()


def login_view() -> None:
    _, center, _ = st.columns([1, 1.2, 1])
    with center:
        st.title("OpsPilot AI")
        st.caption("Multi-agent DevOps incident analysis")
        health = ApiClient().health()
        if health.get("status") != "ok":
            st.error(
                f"Backend status: {health.get('status', 'unknown')}. Check that the API is running."
            )
        with st.form("login", border=True):
            email = st.text_input("Email", autocomplete="username")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
        if submitted:
            try:
                data = ApiClient().login(email.strip(), password)
            except ApiError as exc:
                st.error(str(exc))
            else:
                st.session_state["token"] = data["access_token"]
                st.session_state["user"] = data["user"]
                st.rerun()


# Remember an incident deep link (e.g. from a JIRA ticket or Slack message) across sign-in.
if st.query_params.get("id"):
    st.session_state["pending_incident"] = st.query_params["id"]

if not st.session_state.get("token"):
    login_view()
    st.stop()

pending_incident = st.session_state.pop("pending_incident", None)
if pending_incident:
    st.session_state["current_incident"] = pending_incident

user = st.session_state.get("user") or call(lambda: client().me()) or {}
health = ApiClient().health()

pages = {
    "Operations": [
        st.Page(
            "pages/dashboard.py",
            title="Dashboard",
            icon=":material/dashboard:",
            default=not pending_incident,
        ),
        st.Page("pages/upload_logs.py", title="Log Upload", icon=":material/upload_file:"),
        st.Page(
            "pages/incidents.py",
            title="Incident Analysis",
            icon=":material/troubleshoot:",
            default=bool(pending_incident),
        ),
        st.Page("pages/agent_traces.py", title="Agent Monitor", icon=":material/account_tree:"),
        st.Page("pages/history.py", title="Incident History", icon=":material/history:"),
    ],
    "Configuration": [
        st.Page("pages/knowledge_base.py", title="Knowledge Base", icon=":material/menu_book:"),
        st.Page("pages/settings.py", title="Integration Settings", icon=":material/settings:"),
    ],
}
navigation = st.navigation(pages)

with st.sidebar:
    st.markdown(f"**{user.get('full_name') or user.get('email', '')}**")
    st.caption(f"Role: {user.get('role', '-')}")
    status = health.get("status", "unknown")
    st.caption(
        f"Backend: {status} · LLM: {'on' if health.get('llm_enabled') else 'off (rules only)'}"
    )
    if st.button("Sign out", use_container_width=True):
        logout()
        st.rerun()

demo_banner(health)
navigation.run()
