from __future__ import annotations

import streamlit as st

from components.session import call, client, has_role

st.title("Integration Settings")
st.caption(
    "Secrets are encrypted at rest and never shown again after saving; only the last 4 characters are "
    "displayed. Values set here override the defaults from the server's .env file."
)

if not has_role("admin"):
    st.warning("Only administrators can view or change integrations.")
    st.stop()

items = call(lambda: client().integrations()) or []
by_provider = {i["provider"]: i for i in items}


def status_line(item: dict) -> None:
    state = (
        "✅ configured"
        if item["configured"] and item["enabled"]
        else ("⏸ disabled" if item["configured"] else "❌ not configured")
    )
    demo = " · DEMO MODE (simulated)" if item.get("demo") else ""
    st.markdown(f"**Status:** {state} · source: `{item['source']}`{demo}")
    for name, masked in item["secrets"].items():
        st.caption(f"{name}: {masked or 'not set'}")


def test_button(provider: str) -> None:
    if st.button(f"Test {provider} connection", key=f"test-{provider}"):
        with st.spinner("Contacting the real API..."):
            result = call(lambda: client().test_integration(provider))
        if result and result["ok"]:
            st.success(f"Connected: {result['detail']}")
        elif result:
            st.error(f"Failed: {result['detail']}")


llm = by_provider.get("openai", {})
with st.container(border=True):
    st.subheader("LLM (OpenAI-compatible)")
    if llm:
        status_line(llm)
        st.caption(
            f"Model `{llm['config']['model']}` · embeddings `{llm['config']['embedding_model']}` · "
            f"endpoint {llm['config']['base_url']}"
        )
    st.caption(
        "Configured through OPENAI_API_KEY / OPENAI_BASE_URL / LLM_MODEL in the server .env."
    )

slack = by_provider.get("slack", {})
with st.container(border=True):
    st.subheader("Slack")
    if slack:
        status_line(slack)
    with st.form("slack"):
        enabled = st.toggle("Enabled", value=bool(slack.get("enabled", True)))
        token = st.text_input(
            "Bot token (xoxb-…)", type="password", help="Leave blank to keep the current token"
        )
        channel = st.text_input(
            "Channel ID",
            value=(slack.get("config") or {}).get("channel_id") or "",
            help="e.g. C0123456789. Invite the bot to the channel first.",
        )
        levels = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]
        current = (slack.get("config") or {}).get("notify_min_severity", "HIGH")
        min_sev = st.selectbox(
            "Notify for severity at or above", levels, index=levels.index(current)
        )
        if st.form_submit_button("Save Slack settings", type="primary"):
            saved = call(
                lambda: client().save_slack(
                    {
                        "enabled": enabled,
                        "bot_token": token or None,
                        "channel_id": channel.strip(),
                        "notify_min_severity": min_sev,
                    }
                )
            )
            if saved:
                st.success("Saved")
                st.rerun()
    test_button("slack")

jira = by_provider.get("jira", {})
cfg = jira.get("config") or {}
with st.container(border=True):
    st.subheader("JIRA Cloud")
    if jira:
        status_line(jira)
    with st.form("jira"):
        enabled = st.toggle("Enabled", value=bool(jira.get("enabled", True)))
        base_url = st.text_input(
            "Site URL",
            value=cfg.get("base_url") or "",
            placeholder="https://your-site.atlassian.net",
        )
        email = st.text_input("Account email", value=cfg.get("email") or "")
        api_token = st.text_input(
            "API token", type="password", help="Leave blank to keep the current token"
        )
        c1, c2 = st.columns(2)
        project = c1.text_input(
            "Project key", value=cfg.get("project_key") or "", placeholder="OPS"
        )
        issue_type = c2.text_input("Issue type", value=cfg.get("issue_type") or "Task")
        for_high = st.toggle(
            "Also create tickets for HIGH severity", value=bool(cfg.get("create_for_high", True))
        )
        if st.form_submit_button("Save JIRA settings", type="primary"):
            saved = call(
                lambda: client().save_jira(
                    {
                        "enabled": enabled,
                        "base_url": base_url.strip(),
                        "email": email.strip(),
                        "api_token": api_token or None,
                        "project_key": project.strip().upper(),
                        "issue_type": issue_type.strip(),
                        "create_for_high": for_high,
                    }
                )
            )
            if saved:
                st.success("Saved")
                st.rerun()
    test_button("jira")
