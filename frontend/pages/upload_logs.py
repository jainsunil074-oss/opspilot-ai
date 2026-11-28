from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import streamlit as st

from components.session import call, client, has_role, open_incident

ALLOWED = ["txt", "log", "json", "csv"]
MAX_MB = int(os.environ.get("MAX_UPLOAD_MB", "10"))
MAX_FILES = 10
SAMPLES_DIR = Path(
    os.environ.get("SAMPLES_DIR", Path(__file__).resolve().parents[2] / "test-data" / "samples")
)

st.title("Log Upload")
st.caption(
    f"Supported: {', '.join('.' + a for a in ALLOWED)} · max {MAX_MB} MB per file · up to {MAX_FILES} files. "
    "Secrets (API keys, passwords, tokens, emails) are redacted before storage and before any LLM call."
)

if not has_role("engineer"):
    st.warning("Your role is read-only. Ask an administrator for the engineer role to upload logs.")
    st.stop()


def start_analysis(files: list[tuple[str, bytes, str]], title: str | None) -> None:
    progress = st.progress(0.0, text="Uploading...")
    uploaded: list[dict] = []
    for index, file in enumerate(files, start=1):
        result = call(lambda f=file: client().upload_logs([f]), error_prefix=f"{file[0]}: ")
        if result is None:
            progress.empty()
            return
        uploaded.extend(result)
        progress.progress(index / len(files), text=f"Uploaded {index}/{len(files)}: {file[0]}")
    redactions = sum(u["redaction_count"] for u in uploaded)
    if redactions:
        st.info(f"{redactions} secret(s) were redacted from the uploaded content.")
    st.session_state["last_uploads"] = uploaded
    progress.progress(1.0, text="Starting analysis...")
    started = call(lambda: client().analyze([u["id"] for u in uploaded], title))
    if started:
        open_incident(started["incident_id"])


uploads = st.file_uploader("Drag and drop log files", type=ALLOWED, accept_multiple_files=True)
title = st.text_input(
    "Incident title (optional)",
    max_chars=200,
    placeholder="e.g. Checkout errors after 13:00 deploy",
)

valid: list[tuple[str, bytes, str]] = []
if uploads:
    rows, problems = [], []
    for item in uploads[:MAX_FILES]:
        size_mb = item.size / (1024 * 1024)
        ext = item.name.rsplit(".", 1)[-1].lower() if "." in item.name else ""
        problem = None
        if ext not in ALLOWED:
            problem = "unsupported type"
        elif item.size == 0:
            problem = "empty file"
        elif size_mb > MAX_MB:
            problem = f"exceeds {MAX_MB} MB"
        rows.append(
            {
                "File": item.name,
                "Size (KB)": round(item.size / 1024, 1),
                "Status": problem or "ready",
            }
        )
        if problem:
            problems.append(f"{item.name}: {problem}")
        else:
            valid.append((item.name, item.getvalue(), item.type or "text/plain"))
    if len(uploads) > MAX_FILES:
        problems.append(f"Only the first {MAX_FILES} files will be used.")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    for problem in problems:
        st.warning(problem)

if st.button("Start analysis", type="primary", disabled=not valid):
    start_analysis(valid, title.strip() or None)

st.divider()
st.subheader("Sample log files")
st.caption(
    "Realistic datasets covering six common incident types. Download them or analyse one directly."
)
samples = sorted(SAMPLES_DIR.glob("*.*")) if SAMPLES_DIR.exists() else []
if not samples:
    st.caption(f"No samples found in {SAMPLES_DIR}.")
for sample in samples:
    name_col, dl_col, run_col = st.columns([4, 1, 1])
    name_col.markdown(f"`{sample.name}`")
    content = sample.read_bytes()
    dl_col.download_button("Download", content, file_name=sample.name, key=f"dl-{sample.name}")
    if run_col.button("Analyze", key=f"run-{sample.name}"):
        start_analysis(
            [(sample.name, content, "text/plain")],
            f"Sample: {sample.stem.split('_', 1)[-1].replace('_', ' ')}",
        )
