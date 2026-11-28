"""First-start bootstrap: default tenant and admin account (credentials from environment)."""

from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.core.config import Settings
from backend.core.logging import get_logger
from backend.core.security import hash_password
from backend.schemas.common import Role
from database.models import Tenant, User

logger = get_logger(__name__)


def _slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "default"


def ensure_bootstrap_admin(session_factory: sessionmaker[Session], settings: Settings) -> None:
    with session_factory() as db, db.begin():
        if (db.scalar(select(func.count()).select_from(User)) or 0) > 0:
            return
        slug = _slugify(settings.default_tenant_name)
        tenant = db.scalar(select(Tenant).where(Tenant.slug == slug))
        if tenant is None:
            tenant = Tenant(name=settings.default_tenant_name, slug=slug)
            db.add(tenant)
            db.flush()
        db.add(
            User(
                tenant_id=tenant.id,
                email=settings.admin_email.lower(),
                full_name="Administrator",
                password_hash=hash_password(settings.admin_password),
                role=Role.ADMIN.value,
            )
        )
        logger.info("bootstrap_admin_created", extra={"email": settings.admin_email})
