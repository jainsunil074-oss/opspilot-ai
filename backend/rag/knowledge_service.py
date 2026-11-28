"""Knowledge base: ingest -> redact -> chunk -> embed -> pgvector; semantic search; delete/re-index."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.core.exceptions import ConflictError, NotFoundError, PayloadTooLargeError
from backend.core.logging import get_logger
from backend.core.redaction import redact_text
from backend.rag.chunker import chunk_text
from backend.rag.embeddings import Embedder
from backend.rag.extract import extract_text
from backend.rag.guard import injection_signals
from backend.schemas.agents import RetrievedChunk
from database.models import DocumentChunk, Runbook, User

logger = get_logger(__name__)

DOC_TYPES = ("runbook", "incident_report", "troubleshooting", "technical_doc", "remediation_report")
_EMBED_BATCH = 64


class KnowledgeService:
    def __init__(
        self, db: Session, embedder: Embedder, *, max_bytes: int = 5 * 1024 * 1024
    ) -> None:
        self.db = db
        self.embedder = embedder
        self.max_bytes = max_bytes

    # ------------------------------------------------------------------ commands
    def ingest(
        self,
        user: User,
        *,
        filename: str,
        content: bytes,
        title: str | None,
        doc_type: str,
        content_type: str | None = None,
    ) -> Runbook:
        if len(content) > self.max_bytes:
            raise PayloadTooLargeError(f"Document exceeds {self.max_bytes // (1024 * 1024)} MB")
        text = extract_text(filename, content)
        redacted = redact_text(text)
        sha = hashlib.sha256(redacted.text.encode()).hexdigest()
        if self.db.scalar(
            select(Runbook.id).where(Runbook.tenant_id == user.tenant_id, Runbook.sha256 == sha)
        ):
            raise ConflictError("This document is already in the knowledge base")
        doc = Runbook(
            tenant_id=user.tenant_id,
            uploaded_by=user.id,
            title=(title or filename.rsplit(".", 1)[0].replace("_", " ").replace("-", " "))[:300],
            doc_type=doc_type,
            filename=filename[:255],
            content_type=(content_type or "text/plain")[:100],
            sha256=sha,
            content_text=redacted.text,
            doc_metadata={"redactions": redacted.count, "characters": len(redacted.text)},
            status="pending",
        )
        self.db.add(doc)
        try:
            self.db.flush()
        except IntegrityError as exc:  # concurrent duplicate upload
            raise ConflictError("This document is already in the knowledge base") from exc
        self._index(doc)
        return doc

    def reindex(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> Runbook:
        doc = self.get(tenant_id, document_id)
        self.db.execute(delete(DocumentChunk).where(DocumentChunk.runbook_id == doc.id))
        self._index(doc)
        return doc

    def delete(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> None:
        doc = self.get(tenant_id, document_id)
        self.db.delete(doc)  # chunks cascade (FK ON DELETE CASCADE)

    def _index(self, doc: Runbook) -> None:
        chunks = chunk_text(doc.content_text)
        suspicious = 0
        try:
            vectors: list[list[float]] = []
            texts = [f"{doc.title}\n{c.heading or ''}\n{c.content}" for c in chunks]
            for i in range(0, len(texts), _EMBED_BATCH):
                vectors.extend(self.embedder.embed_documents(texts[i : i + _EMBED_BATCH]))
        except Exception as exc:
            doc.status = "failed"
            doc.doc_metadata = {
                **doc.doc_metadata,
                "index_error": f"{type(exc).__name__}: {exc}"[:500],
            }
            logger.warning(
                "kb_index_failed", extra={"document_id": str(doc.id), "error": str(exc)[:200]}
            )
            return
        for chunk, vector in zip(chunks, vectors, strict=True):
            signals = injection_signals(chunk.content)
            suspicious += bool(signals)
            self.db.add(
                DocumentChunk(
                    runbook_id=doc.id,
                    tenant_id=doc.tenant_id,
                    chunk_index=chunk.index,
                    content=chunk.content,
                    token_count=len(chunk.content) // 4,
                    embedding=vector,
                    chunk_metadata={
                        "heading": chunk.heading,
                        "embedding_model": self.embedder.model_name,
                        "injection_signals": signals,
                    },
                )
            )
        doc.chunk_count = len(chunks)
        doc.status = "indexed"
        doc.doc_metadata = {
            **{k: v for k, v in doc.doc_metadata.items() if k != "index_error"},
            "embedding_model": self.embedder.model_name,
            "suspicious_chunks": suspicious,
        }
        self.db.flush()

    # ------------------------------------------------------------------ queries
    def get(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> Runbook:
        doc = self.db.scalar(
            select(Runbook).where(Runbook.id == document_id, Runbook.tenant_id == tenant_id)
        )
        if doc is None:
            raise NotFoundError("Document not found")
        return doc

    def list_documents(self, tenant_id: uuid.UUID, doc_type: str | None = None) -> list[Runbook]:
        stmt = select(Runbook).where(Runbook.tenant_id == tenant_id)
        if doc_type:
            stmt = stmt.where(Runbook.doc_type == doc_type)
        return list(self.db.scalars(stmt.order_by(Runbook.created_at.desc())))

    def stats(self, tenant_id: uuid.UUID) -> dict[str, Any]:
        rows = self.db.execute(
            select(Runbook.doc_type, func.count(), func.coalesce(func.sum(Runbook.chunk_count), 0))
            .where(Runbook.tenant_id == tenant_id)
            .group_by(Runbook.doc_type)
        ).all()
        return {
            "by_type": {t: int(c) for t, c, _ in rows},
            "chunks": int(sum(int(n) for *_, n in rows)),
        }

    def search(
        self,
        tenant_id: uuid.UUID,
        query: str,
        *,
        top_k: int = 5,
        min_similarity: float = 0.0,
        include_suspicious: bool = True,
    ) -> list[RetrievedChunk]:
        if not query.strip():
            return []
        vector = self.embedder.embed_query(query)
        distance = DocumentChunk.embedding.cosine_distance(vector)
        rows = self.db.execute(
            select(DocumentChunk, Runbook.title, Runbook.doc_type, distance.label("distance"))
            .join(Runbook, Runbook.id == DocumentChunk.runbook_id)
            .where(
                DocumentChunk.tenant_id == tenant_id,
                Runbook.status == "indexed",
                # never compare vectors from different embedding models
                DocumentChunk.chunk_metadata["embedding_model"].astext == self.embedder.model_name,
            )
            .order_by(distance)
            .limit(top_k * 3)
        ).all()
        results: list[RetrievedChunk] = []
        for chunk, title, doc_type, dist in rows:
            similarity = 1.0 - float(dist)
            suspicious = bool(chunk.chunk_metadata.get("injection_signals"))
            if similarity < min_similarity or (suspicious and not include_suspicious):
                continue
            results.append(
                RetrievedChunk(
                    document_id=str(chunk.runbook_id),
                    title=title,
                    doc_type=doc_type,
                    chunk_index=chunk.chunk_index,
                    content=chunk.content,
                    similarity=similarity,
                    suspicious=suspicious,
                )
            )
            if len(results) >= top_k:
                break
        return results
