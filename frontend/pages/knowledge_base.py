from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import streamlit as st

from components.session import call, client, has_role

DOC_TYPES = {
    "runbook": "Operational runbook",
    "incident_report": "Historical incident report / postmortem",
    "troubleshooting": "Troubleshooting guide",
    "technical_doc": "Technical documentation",
    "remediation_report": "Previous remediation report",
}
KB_SAMPLES = Path(
    os.environ.get(
        "KB_SAMPLES_DIR", Path(__file__).resolve().parents[2] / "test-data" / "knowledge"
    )
)

st.title("Knowledge Base")
st.caption(
    "Runbooks and past incidents the Remediation Agent retrieves (RAG over pgvector) and cites. "
    "Secrets are redacted on upload; chunks that look like prompt-injection are never sent to the LLM."
)

if has_role("engineer"):
    with st.expander("Upload documents", expanded=False):
        files = st.file_uploader(
            "Documents (.md, .txt, .pdf, .log, .json, .csv)",
            accept_multiple_files=True,
            type=["md", "markdown", "txt", "pdf", "log", "json", "csv"],
        )
        doc_type = st.selectbox("Document type", list(DOC_TYPES), format_func=DOC_TYPES.get)
        title = st.text_input("Title (optional, single file only)")
        if st.button("Upload & index", type="primary", disabled=not files):
            for f in files or []:
                with st.spinner(f"Indexing {f.name}..."):
                    doc = call(
                        lambda f=f: client().kb_upload(
                            f.name, f.getvalue(), doc_type, title if len(files) == 1 else None
                        ),
                        error_prefix=f"{f.name}: ",
                    )
                if doc:
                    st.success(f"{doc['title']}: {doc['status']}, {doc['chunk_count']} chunks")
        samples = sorted(KB_SAMPLES.glob("*.md")) if KB_SAMPLES.exists() else []
        if samples and st.button(f"Load {len(samples)} sample documents"):
            for path in samples:
                kind = "incident_report" if "postmortem" in path.name else "runbook"
                call(
                    lambda p=path, k=kind: client().kb_upload(p.name, p.read_bytes(), k, None),
                    error_prefix=f"{path.name}: ",
                )
            st.rerun()

st.subheader("Semantic search")
query = st.text_input(
    "Ask the knowledge base", placeholder="e.g. payment API returns 500 from card processor"
)
if query.strip():
    hits = call(lambda: client().kb_search(query.strip(), top_k=5)) or []
    if not hits:
        st.caption("No matching chunks.")
    for hit in hits:
        flag = " · ⚠️ flagged as possible prompt injection" if hit["suspicious"] else ""
        with st.expander(
            f"{hit['similarity']:.3f} · {hit['title']} (chunk {hit['chunk_index']}){flag}"
        ):
            st.markdown(hit["content"])

st.subheader("Indexed documents")
listing = call(lambda: client().kb_list())
if not listing:
    st.stop()
docs, meta = listing
cols = st.columns(3)
cols[0].metric("Documents", len(docs))
cols[1].metric("Chunks", meta.get("chunks", 0))
cols[2].metric("Embedding model", meta.get("embedding_model", "-"))
if not docs:
    st.info("No documents yet. Upload runbooks or load the samples above.")
    st.stop()
frame = pd.DataFrame(
    [
        {
            "Title": d["title"],
            "Type": d["doc_type"],
            "Status": d["status"],
            "Chunks": d["chunk_count"],
            "Redactions": d["doc_metadata"].get("redactions", 0),
            "Suspicious chunks": d["doc_metadata"].get("suspicious_chunks", 0),
            "Embedding": d["doc_metadata"].get("embedding_model", "-"),
            "Uploaded": d["created_at"][:19],
            "id": d["id"],
        }
        for d in docs
    ]
)
st.dataframe(frame.drop(columns=["id"]), hide_index=True, use_container_width=True)

if has_role("engineer"):
    chosen = st.selectbox(
        "Manage document",
        [d["id"] for d in docs],
        format_func=lambda i: next(d["title"] for d in docs if d["id"] == i),
    )
    left, right, _ = st.columns([1, 1, 4])
    if left.button("Re-index", use_container_width=True) and call(
        lambda: client().kb_reindex(chosen)
    ):
        st.success("Re-indexed")
        st.rerun()
    if right.button("Delete", use_container_width=True) and call(
        lambda: client().kb_delete(chosen)
    ):
        st.rerun()
