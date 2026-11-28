from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from backend.api.deps import client_ip, get_current_user, get_db, require_role, settings_dep
from backend.core.config import Settings
from backend.core.exceptions import PayloadTooLargeError
from backend.rag.knowledge_service import KnowledgeService
from backend.schemas.api import DocType, KnowledgeDocOut, KnowledgeHit
from backend.schemas.common import ApiResponse, Role, ok
from backend.services.audit import record_audit
from backend.services.file_service import sanitize_filename
from database.models import User

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])


def _service(request: Request, db: Session, settings: Settings) -> KnowledgeService:
    return KnowledgeService(
        db,
        request.app.state.analysis_runner.embedder,
        max_bytes=settings.max_kb_upload_mb * 1024 * 1024,
    )


@router.post(
    "/upload",
    response_model=ApiResponse[KnowledgeDocOut],
    status_code=status.HTTP_201_CREATED,
    summary="Upload a runbook / incident report / doc (txt, md, pdf, log, json, csv) and index it",
)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    doc_type: DocType = Form(...),
    title: str | None = Form(default=None, max_length=300),
    user: User = Depends(require_role(Role.ENGINEER)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[KnowledgeDocOut]:
    limit = settings.max_kb_upload_mb * 1024 * 1024
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise PayloadTooLargeError(f"Document exceeds the {settings.max_kb_upload_mb} MB limit")
    filename = sanitize_filename(file.filename or "document.txt")
    doc = _service(request, db, settings).ingest(
        user,
        filename=filename,
        content=content,
        title=title,
        doc_type=doc_type,
        content_type=file.content_type,
    )
    record_audit(
        db,
        "knowledge.uploaded",
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_type="runbook",
        resource_id=doc.id,
        details={
            "filename": filename,
            "doc_type": doc_type,
            "chunks": doc.chunk_count,
            "status": doc.status,
        },
        ip_address=client_ip(request),
    )
    return ok(KnowledgeDocOut.model_validate(doc))


@router.get("", response_model=ApiResponse[list[KnowledgeDocOut]], summary="List indexed documents")
def list_documents(
    request: Request,
    doc_type: DocType | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[list[KnowledgeDocOut]]:
    service = _service(request, db, settings)
    docs = [
        KnowledgeDocOut.model_validate(d) for d in service.list_documents(user.tenant_id, doc_type)
    ]
    return ok(docs, **service.stats(user.tenant_id), embedding_model=service.embedder.model_name)


@router.get("/search", response_model=ApiResponse[list[KnowledgeHit]], summary="Semantic search")
def search(
    request: Request,
    q: str = Query(min_length=2, max_length=1000),
    top_k: int = Query(default=5, ge=1, le=20),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[list[KnowledgeHit]]:
    hits = _service(request, db, settings).search(user.tenant_id, q, top_k=top_k)
    return ok([KnowledgeHit(**h.model_dump()) for h in hits])


@router.get("/{document_id}", response_model=ApiResponse[KnowledgeDocOut])
def get_document(
    document_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[KnowledgeDocOut]:
    doc = _service(request, db, settings).get(user.tenant_id, document_id)
    return ok(KnowledgeDocOut.model_validate(doc), preview=doc.content_text[:3000])


@router.post("/{document_id}/reindex", response_model=ApiResponse[KnowledgeDocOut])
def reindex(
    document_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role(Role.ENGINEER)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[KnowledgeDocOut]:
    doc = _service(request, db, settings).reindex(user.tenant_id, document_id)
    record_audit(
        db,
        "knowledge.reindexed",
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_type="runbook",
        resource_id=doc.id,
        ip_address=client_ip(request),
    )
    return ok(KnowledgeDocOut.model_validate(doc))


@router.delete("/{document_id}", response_model=ApiResponse[dict[str, str]])
def delete_document(
    document_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role(Role.ENGINEER)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[dict[str, str]]:
    _service(request, db, settings).delete(user.tenant_id, document_id)
    record_audit(
        db,
        "knowledge.deleted",
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_type="runbook",
        resource_id=document_id,
        ip_address=client_ip(request),
    )
    return ok({"deleted": str(document_id)})
