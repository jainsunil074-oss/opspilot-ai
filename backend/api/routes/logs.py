from __future__ import annotations

from fastapi import APIRouter, Depends, File, Request, UploadFile, status
from sqlalchemy.orm import Session

from backend.api.deps import client_ip, get_db, require_role, settings_dep
from backend.core.config import Settings
from backend.core.exceptions import PayloadTooLargeError, ValidationFailedError
from backend.schemas.api import UploadedFileOut
from backend.schemas.common import ApiResponse, Role, ok
from backend.services.audit import record_audit
from backend.services.file_service import FileService, IncomingFile
from database.models import User

router = APIRouter(prefix="/api/logs", tags=["logs"])
MAX_FILES_PER_REQUEST = 10


async def _read_limited(upload: UploadFile, limit: int) -> bytes:
    # Read at most limit+1 bytes so oversized uploads are rejected without buffering them fully.
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLargeError(
            f"'{upload.filename}' exceeds the {limit // (1024 * 1024)} MB limit"
        )
    return data


@router.post(
    "/upload",
    response_model=ApiResponse[list[UploadedFileOut]],
    status_code=status.HTTP_201_CREATED,
    summary="Upload one or more TXT/LOG/JSON/CSV log files",
)
async def upload_logs(
    request: Request,
    files: list[UploadFile] = File(...),
    user: User = Depends(require_role(Role.ENGINEER)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dep),
) -> ApiResponse[list[UploadedFileOut]]:
    if not files:
        raise ValidationFailedError("No files provided")
    if len(files) > MAX_FILES_PER_REQUEST:
        raise ValidationFailedError(f"At most {MAX_FILES_PER_REQUEST} files per upload")
    service = FileService(settings)
    stored = []
    for upload in files:
        content = await _read_limited(upload, settings.max_upload_bytes)
        record = service.store(
            db, user, IncomingFile(upload.filename or "upload", content, upload.content_type)
        )
        stored.append(record)
        record_audit(
            db,
            "logs.uploaded",
            tenant_id=user.tenant_id,
            user_id=user.id,
            resource_type="uploaded_file",
            resource_id=record.id,
            details={
                "filename": record.filename,
                "size": record.size_bytes,
                "redactions": record.redaction_count,
            },
            ip_address=client_ip(request),
        )
    return ok([UploadedFileOut.model_validate(r) for r in stored])
