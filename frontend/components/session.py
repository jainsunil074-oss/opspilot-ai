"""Session-state helpers: authenticated client, error handling, navigation targets."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

import streamlit as st

from services.api_client import ApiClient, ApiError

T = TypeVar("T")

INCIDENT_PAGE = "pages/incidents.py"
AGENTS_PAGE = "pages/agent_traces.py"


def client() -> ApiClient:
    return ApiClient(token=st.session_state.get("token"))


def logout() -> None:
    for key in ("token", "user"):
        st.session_state.pop(key, None)


def call(fn: Callable[[], T], *, error_prefix: str = "") -> T | None:
    """Run an API call; show errors inline and force re-login on 401."""
    try:
        return fn()
    except ApiError as exc:
        if exc.status == 401:
            logout()
            st.warning("Your session expired. Please sign in again.")
            st.rerun()
        st.error(f"{error_prefix}{exc}")
        return None


def open_incident(incident_id: str, page: str = INCIDENT_PAGE) -> None:
    st.session_state["current_incident"] = incident_id
    st.switch_page(page)


def has_role(minimum: str) -> bool:
    rank = {"viewer": 0, "engineer": 1, "admin": 2}
    user: dict[str, Any] = st.session_state.get("user") or {}
    return rank.get(user.get("role", "viewer"), 0) >= rank[minimum]
