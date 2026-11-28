"""Append-only audit trail for security-relevant actions."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from database.models import AuditLog


def record_audit(
    db: Session,
    action: str,
    *,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: str | uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> None:
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            user_id=user_id,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            details=details or {},
            ip_address=ip_address,
        )
    )
