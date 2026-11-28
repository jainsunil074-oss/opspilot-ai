"""Design tokens + custom CSS. Colours use translucent fills so they work in light and dark themes."""

from __future__ import annotations

import streamlit as st

SEVERITY_COLORS: dict[str, str] = {
    "CRITICAL": "#E5484D",
    "HIGH": "#F76B15",
    "MEDIUM": "#E2A336",
    "LOW": "#30A46C",
}
SEVERITY_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW"]
STATUS_COLORS: dict[str, str] = {
    "pending": "#8B8D98",
    "running": "#3E63DD",
    "awaiting_approval": "#E2A336",
    "completed": "#30A46C",
    "failed": "#E5484D",
    "rejected": "#8B8D98",
    "resolved": "#12A594",
    "succeeded": "#30A46C",
    "skipped": "#8B8D98",
    "not_run": "#8B8D98",
}

_CSS = """
<style>
  .block-container { padding-top: 2rem; max-width: 1400px; }
  h1, h2, h3 { letter-spacing: -0.01em; }
  [data-testid="stMetric"] {
    background: rgba(127,127,127,0.06);
    border: 1px solid rgba(127,127,127,0.18);
    border-radius: 10px; padding: 12px 16px;
  }
  [data-testid="stMetricValue"] { font-variant-numeric: tabular-nums; }
  .ops-badge {
    display: inline-block; padding: 2px 10px; border-radius: 999px;
    font-size: 0.78rem; font-weight: 600; letter-spacing: 0.03em;
    border: 1px solid currentColor; white-space: nowrap;
  }
  .ops-card {
    border: 1px solid rgba(127,127,127,0.22); border-radius: 10px;
    padding: 12px 14px; height: 100%; background: rgba(127,127,127,0.04);
  }
  .ops-card .label { font-size: 0.75rem; opacity: 0.7; text-transform: uppercase; letter-spacing: 0.05em; }
  .ops-card .value { font-size: 1rem; font-weight: 600; margin-top: 2px; }
  .ops-pipeline { display: flex; gap: 8px; align-items: stretch; flex-wrap: wrap; margin: 8px 0 16px; }
  .ops-step {
    flex: 1 1 150px; border-radius: 10px; padding: 10px 12px;
    border: 1px solid rgba(127,127,127,0.25); border-top: 4px solid var(--c);
    background: rgba(127,127,127,0.04);
  }
  .ops-step .name { font-weight: 600; font-size: 0.9rem; }
  .ops-step .st { font-size: 0.78rem; color: var(--c); font-weight: 600; text-transform: uppercase; }
  .ops-step .meta { font-size: 0.75rem; opacity: 0.7; }
  .ops-demo-banner {
    background: rgba(226,163,54,0.15); border: 1px solid #E2A336; color: inherit;
    padding: 6px 12px; border-radius: 8px; font-size: 0.85rem; margin-bottom: 12px;
  }
  code { font-size: 0.82rem; }
</style>
"""


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)
